import os
from unittest import mock

from snapkeep.repo import Repo, RepoError
from snapkeep.snapshot import backup, diff, restore

from .helpers import TempCase


class SnapshotTest(TempCase):
    def test_round_trip_keeps_content_times_and_empty_folders(self):
        self.write("a.txt", b"alpha")
        nested = self.write("deep/er/ünï.bin", bytes(range(256)))
        os.utime(nested, ns=(10**18, 10**18))
        (self.source / "empty").mkdir()

        snapshot, _, problems = backup(self.repo, self.source)
        self.assertEqual(problems, [])
        target = self.root / "out"
        self.assertEqual(restore(self.repo, snapshot, target), (2, []))
        self.assertEqual((target / "a.txt").read_bytes(), b"alpha")
        self.assertEqual((target / "deep/er/ünï.bin").read_bytes(), bytes(range(256)))
        self.assertEqual((target / "deep/er/ünï.bin").stat().st_mtime_ns, 10**18)
        self.assertTrue((target / "empty").is_dir())

    def test_second_backup_only_adds_changes_and_old_snapshot_survives(self):
        self.write("a", b"one")
        self.write("b", b"unchanged")
        first, _, _ = backup(self.repo, self.source)
        _, added, _ = backup(self.repo, self.source)
        self.assertEqual(added, 0)
        self.write("a", b"two")
        backup(self.repo, self.source)
        self.assertEqual(len(self.objects()), 3)
        restore(self.repo, first, self.root / "old")
        self.assertEqual((self.root / "old/a").read_bytes(), b"one")

    def backup_counting_reads(self, **options):
        with mock.patch.object(Repo, "add_file", autospec=True, side_effect=Repo.add_file) as add:
            snapshot, _, problems = backup(self.repo, self.source, **options)
        self.reads = sorted(call.args[1].name for call in add.call_args_list)
        return snapshot, problems

    def test_unchanged_files_are_not_read_again(self):
        same, edited, touched = (self.write(n, b"1234") for n in ("same", "edited", "touched"))
        for path in (same, edited, touched):
            os.utime(path, ns=(10**18, 10**18))
        first, _ = self.backup_counting_reads()
        self.assertEqual(len(self.reads), 3)

        edited.write_bytes(b"12345")
        os.utime(edited, ns=(10**18, 10**18))
        os.utime(touched, ns=(10**18 + 100, 10**18 + 100))
        second, _ = self.backup_counting_reads()
        self.assertEqual(self.reads, ["edited", "touched"])
        self.assertIn(first["files"][1], second["files"])
        self.backup_counting_reads(full=True)
        self.assertEqual(len(self.reads), 3)

    def test_recently_modified_files_are_read_again(self):
        self.write("a", b"one")
        self.backup_counting_reads()
        self.backup_counting_reads()
        self.assertEqual(self.reads, ["a"])

    def test_missing_object_is_stored_again(self):
        os.utime(self.write("a", b"one"), ns=(10**18, 10**18))
        self.backup_counting_reads()
        self.objects()[0].unlink()
        self.backup_counting_reads()
        self.assertEqual((self.reads, len(self.objects())), (["a"], 1))

    def test_other_folders_are_not_used_for_comparison(self):
        os.utime(self.write("a", b"one"), ns=(10**18, 10**18))
        other = self.root / "other"
        other.mkdir()
        (other / "a").write_bytes(b"two")
        os.utime(other / "a", ns=(10**18, 10**18))
        backup(self.repo, other)
        self.backup_counting_reads()
        self.assertEqual(self.reads, ["a"])

    def test_damaged_old_snapshot_does_not_block_a_backup(self):
        self.write("a", b"one")
        (self.repo.snapshots / "old.json").write_text("junk")
        snapshot, problems = self.backup_counting_reads()
        self.assertEqual(len(snapshot["files"]), 1)
        self.assertIn("reading every file", problems[0])

    def test_exclude_patterns(self):
        for name in ("build/out", "sub/build/out", "sub/a.log", "a.log", "sub/keep", "docs/tmp/x"):
            self.write(name, b"x")

        def kept(*patterns):
            snapshot, _, problems = backup(self.repo, self.source, exclude=patterns)
            self.assertEqual(problems, [])
            return {f["path"] for f in snapshot["files"]} | set(snapshot["dirs"])

        everything = kept()
        for patterns, gone in (
            (["*.log"], {"a.log", "sub/a.log"}),
            (["/*.log"], {"a.log"}),
            (["build"], {"build", "build/out", "sub/build", "sub/build/out"}),
            (["/build/"], {"build", "build/out"}),
            (["docs/tmp", "keep"], {"docs/tmp", "docs/tmp/x", "sub/keep"}),
            (["nothing"], set()),
        ):
            with self.subTest(patterns=patterns):
                self.assertEqual(everything - kept(*patterns), gone)

    def test_empty_exclude_patterns_are_refused(self):
        for pattern in ("", ".", "/"):
            with self.subTest(pattern=pattern), self.assertRaisesRegex(RepoError, "names no file"):
                backup(self.repo, self.source, exclude=[pattern])

    def test_diff_compares_content_only(self):
        for name in ("same", "edited", "gone"):
            self.write(name, b"1")
        old, _, _ = backup(self.repo, self.source)
        os.utime(self.source / "same", ns=(10**18, 10**18))
        self.write("edited", b"2")
        (self.source / "gone").unlink()
        self.write("sub/new", b"1")
        new, _, _ = backup(self.repo, self.source)
        self.assertEqual(diff(old, new), (["sub/new"], ["gone"], ["edited"]))
        self.assertEqual(diff(new, old), (["gone"], ["sub/new"], ["edited"]))
        self.assertEqual(diff(new, new), ([], [], []))

    def test_repository_inside_the_source_is_not_backed_up(self):
        self.write("a", b"a")
        inner = Repo.init(self.source / "backups")
        snapshot, _, _ = backup(inner, self.source)
        self.assertEqual([f["path"] for f in snapshot["files"]], ["a"])
        self.assertEqual(snapshot["dirs"], [])
        with self.assertRaisesRegex(RepoError, "inside the repository"):
            backup(inner, inner.objects)

    def test_unreadable_file_is_reported_and_the_rest_is_saved(self):
        bad = self.write("bad", b"x")
        self.write("good", b"y")
        real = Repo.add_file

        def add_file(repo, path):
            if path == bad:
                raise PermissionError(13, "Permission denied", str(path))
            return real(repo, path)

        with mock.patch.object(Repo, "add_file", add_file):
            snapshot, _, problems = backup(self.repo, self.source)
        self.assertEqual([f["path"] for f in snapshot["files"]], ["good"])
        self.assertEqual(len(problems), 1)
        self.assertIn("Permission denied", problems[0])

    def test_repository_failure_stops_the_backup(self):
        self.write("a", b"a")
        with mock.patch.object(Repo, "add_file", side_effect=OSError(28, "No space left")):
            with self.assertRaises(OSError):
                backup(self.repo, self.source)
        self.assertEqual(self.repo.list_snapshots(), [])

    def test_many_files_keep_their_order_and_content(self):
        for number in range(60):
            self.write(f"{number:02}", b"%d" % (number % 20))
        snapshot, added, problems = backup(self.repo, self.source)
        self.assertEqual(problems, [])
        self.assertEqual([f["path"] for f in snapshot["files"]], [f"{n:02}" for n in range(60)])
        self.assertEqual(added, sum(p.stat().st_size for p in self.objects()))
        self.assertEqual(restore(self.repo, snapshot, self.root / "out"), (60, []))
        self.assertEqual((self.root / "out/47").read_bytes(), b"7")

    def test_links_are_skipped_with_a_warning(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "secret").write_bytes(b"s")
        try:
            (self.source / "link").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("creating links needs extra rights here")
        snapshot, _, problems = backup(self.repo, self.source)
        self.assertEqual((snapshot["files"], snapshot["dirs"]), ([], []))
        self.assertIn("skipped", problems[0])

    def test_restore_refuses_a_folder_with_files(self):
        self.write("a", b"new")
        snapshot, _, _ = backup(self.repo, self.source)
        with self.assertRaisesRegex(RepoError, "not an empty folder"):
            restore(self.repo, snapshot, self.source)

    def test_restore_refuses_paths_outside_the_target(self):
        self.write("a", b"a")
        snapshot, _, _ = backup(self.repo, self.source)
        for number, name in enumerate(("../evil", str(self.root / "evil"), ".")):
            snapshot["files"][0]["path"] = name
            with self.subTest(name=name), self.assertRaisesRegex(RepoError, "unsafe path"):
                restore(self.repo, snapshot, self.root / f"out{number}")
        self.assertFalse((self.root / "evil").exists())

    def test_restore_continues_past_a_damaged_object(self):
        self.write("a", b"a")
        self.write("b", b"b")
        snapshot, _, _ = backup(self.repo, self.source)
        self.repo._object_path(snapshot["files"][0]["sha256"]).write_bytes(b"junk")
        restored, problems = restore(self.repo, snapshot, self.root / "out")
        self.assertEqual((restored, len(problems)), (1, 1))
        self.assertEqual((self.root / "out/b").read_bytes(), b"b")
