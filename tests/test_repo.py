import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from snapkeep.repo import CHUNK, DamagedError, Repo, RepoError

from .helpers import TempCase


class RepoTest(TempCase):
    def test_init_refuses_a_folder_with_files(self):
        self.write("a.txt", b"a")
        with self.assertRaises(RepoError):
            Repo.init(self.source)
        self.assertEqual([p.name for p in self.source.iterdir()], ["a.txt"])

    def test_open_rejects_other_folders_and_newer_formats(self):
        with self.assertRaisesRegex(RepoError, "not a snapkeep repository"):
            Repo.open(self.source)
        (self.repo.path / "config.json").write_text(json.dumps({"format": 99}))
        with self.assertRaisesRegex(RepoError, "format 99"):
            Repo.open(self.repo.path)

    def test_lock_allows_one_holder(self):
        for _ in range(2):  # the second round proves that leaving the block releases it
            with self.repo.lock():
                with self.assertRaisesRegex(RepoError, "in use"):
                    with Repo.open(self.repo.path).lock():
                        self.fail("locked twice")

    def test_object_round_trip(self):
        for data in (b"", b"hello", b"\0" * (3 * CHUNK + 7)):
            with self.subTest(size=len(data)):
                digest, size, _ = self.repo.add_file(self.write("f", data))
                self.assertEqual((digest, size), (hashlib.sha256(data).hexdigest(), len(data)))
                out = self.root / f"out{size}"
                self.repo.extract(digest, out)
                self.assertEqual(out.read_bytes(), data)

    def test_same_content_is_stored_once(self):
        first = self.repo.add_file(self.write("a", b"same"))
        second = self.repo.add_file(self.write("b", b"same"))
        self.assertGreater(first[2], 0)
        self.assertEqual(second[2], 0)
        self.assertEqual(len(self.objects()), 1)
        self.assertEqual(list(self.repo.tmp.iterdir()), [])

    def test_same_content_from_two_threads_is_counted_once(self):
        files = [self.write(name, b"same") for name in "ab"]
        # Hold both threads after they saw that the object does not exist yet.
        barrier, flush = threading.Barrier(2, timeout=10), Repo._flush

        def flush_together(out):
            flush(out)
            barrier.wait()

        with mock.patch.object(Repo, "_flush", staticmethod(flush_together)):
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(self.repo.add_file, files))
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(sorted(added > 0 for _, _, added in results), [False, True])
        self.assertEqual(len(self.objects()), 1)
        self.assertEqual(list(self.repo.tmp.iterdir()), [])

    def test_damaged_or_missing_object_leaves_no_file(self):
        digest, _, _ = self.repo.add_file(self.write("a", b"important data"))
        good = self.objects()[0].read_bytes()
        out = self.root / "out"
        other = self.repo.add_file(self.write("b", b"other"))[0]
        swapped = self.repo._object_path(other).read_bytes()
        for bad in (b"garbage", b"", good[:-6], swapped):
            with self.subTest(bad=bad):
                self.repo._object_path(digest).write_bytes(bad)
                with self.assertRaisesRegex(RepoError, "damaged"):
                    self.repo.extract(digest, out)
                self.assertFalse(out.exists())
        self.repo._object_path(digest).unlink()
        with self.assertRaisesRegex(RepoError, "missing"):
            self.repo.extract(digest, out)

    def test_verify_list_and_remove_objects(self):
        digest = self.repo.add_file(self.write("a", b"important data"))[0]
        self.repo.verify(digest)
        path = self.objects()[0]
        (path.parent / "desktop.ini").write_bytes(b"not an object")
        self.assertEqual(self.repo.list_objects(), [digest])
        path.write_bytes(b"garbage")
        with self.assertRaises(DamagedError):
            self.repo.verify(digest)
        self.assertEqual(self.repo.remove_object(digest), len(b"garbage"))
        self.assertEqual(self.repo.list_objects(), [])
        with self.assertRaisesRegex(RepoError, "missing"):
            self.repo.verify(digest)

    def test_failed_read_names_the_source_file(self):
        source = mock.Mock()
        source.name = "locked.db"
        source.read.side_effect = PermissionError(13, "Permission denied")
        with self.assertRaises(PermissionError) as caught:
            self.repo._read(source)
        self.assertEqual(caught.exception.filename, "locked.db")

    def test_object_names_cannot_form_paths(self):
        with self.assertRaisesRegex(RepoError, "invalid object name"):
            self.repo.extract("../config.json", self.root / "out")

    def test_damaged_snapshots_are_reported(self):
        good = {"id": "good", "created": "1", "files": []}
        self.repo.save_snapshot(good)
        damaged = self.repo.snapshots / "bad.json"
        for bad in ("{", "[]", json.dumps(good),
                    json.dumps({"id": "bad", "created": "1", "files": [{"sha256": "../x"}]}),
                    json.dumps({"id": "bad", "created": "1", "files": [{"path": "a"}]})):
            with self.subTest(bad=bad):
                damaged.write_text(bad)
                snapshots, problems = self.repo.read_snapshots()
                self.assertEqual(snapshots, [good])
                self.assertEqual(len(problems), 1)
                with self.assertRaisesRegex(RepoError, "bad.json is damaged"):
                    self.repo.list_snapshots()

    def test_missing_snapshot_folder_is_not_an_empty_repository(self):
        self.repo.snapshots.rmdir()
        with self.assertRaises(FileNotFoundError):
            self.repo.list_snapshots()

    def test_find_snapshot(self):
        with self.assertRaisesRegex(RepoError, "no snapshots"):
            self.repo.find_snapshot("latest")
        for number, name in enumerate(("aa1", "ab2")):
            self.repo.save_snapshot({"id": name, "created": str(number), "files": []})
        self.assertEqual(self.repo.find_snapshot("latest")["id"], "ab2")
        self.assertEqual(self.repo.find_snapshot("aa")["id"], "aa1")
        with self.assertRaisesRegex(RepoError, "several"):
            self.repo.find_snapshot("a")
        with self.assertRaisesRegex(RepoError, "no snapshot"):
            self.repo.find_snapshot("zz")
