from datetime import datetime
from unittest import mock

from snapkeep.maintenance import check, forget, prune
from snapkeep.repo import Repo, RepoError
from snapkeep.snapshot import backup, restore

from .helpers import TempCase


class CheckTest(TempCase):
    def damage(self, digest):
        self.repo._object_path(digest).write_bytes(b"junk")

    def test_healthy_repository(self):
        self.write("a", b"1")
        self.write("b", b"2")
        backup(self.repo, self.source)
        self.assertEqual(check(self.repo), (1, 2, []))

    def test_reports_every_kind_of_problem_and_changes_nothing(self):
        self.write("bad", b"1")
        self.write("gone", b"2")
        snapshot, _, _ = backup(self.repo, self.source)
        backup(self.repo, self.source)
        unused = self.repo.add_file(self.write("bad", b"unused"))[0]
        bad, gone = (f["sha256"] for f in snapshot["files"])
        self.damage(bad)
        self.damage(unused)
        self.repo.remove_object(gone)
        (self.repo.snapshots / "x.json").write_text("{")

        snapshots, objects, problems = check(self.repo)
        self.assertEqual((snapshots, objects, len(problems)), (2, 3, 4))
        text = "\n".join(problems)
        self.assertIn("x.json is damaged", text)
        self.assertRegex(text, rf"{bad[:12]} is damaged \(bad in \S+ and 1 more\)")
        self.assertRegex(text, rf"{gone[:12]} is missing \(gone in \S+ and 1 more\)")
        self.assertIn(f"{unused[:12]} is damaged (not used by any snapshot)", text)
        self.assertEqual(len(self.objects()), 2)

    def test_backup_after_repair_heals_old_snapshots(self):
        self.write("a", b"important")
        first, _, _ = backup(self.repo, self.source)
        self.damage(first["files"][0]["sha256"])
        self.assertIn("damaged, removed", check(self.repo, repair=True)[2][0])
        backup(self.repo, self.source)
        self.assertEqual(check(self.repo)[2], [])
        self.assertEqual(restore(self.repo, first, self.root / "out"), (1, []))

    def test_repair_keeps_objects_it_could_not_read(self):
        self.write("a", b"1")
        backup(self.repo, self.source)
        with mock.patch.object(Repo, "verify", side_effect=PermissionError(13, "denied")):
            self.assertEqual(len(check(self.repo, repair=True)[2]), 1)
        self.assertEqual(len(self.objects()), 1)


class ForgetTest(TempCase):
    def snap(self, *days, source="docs"):
        """Save one snapshot per local 'YYYY-MM-DD HH' time; its id is that text."""
        for day in days:
            name = f"{source} {day}"
            created = datetime.strptime(day, "%Y-%m-%d %H").astimezone().isoformat()
            self.repo.save_snapshot(
                {"id": name, "created": created, "source": source, "files": []})

    def left(self, **keep):
        kept, removed = forget(self.repo, keep)
        left = [s["id"] for s in self.repo.list_snapshots()]
        self.assertEqual([s["id"] for s in kept], left)
        self.assertFalse(set(left) & {s["id"] for s in removed})
        return [name.removeprefix("docs ") for name in left]

    def test_last(self):
        self.snap("2026-01-01 08", "2026-01-01 09", "2026-01-01 10")
        self.assertEqual(self.left(last=2), ["2026-01-01 09", "2026-01-01 10"])
        self.assertEqual(self.left(last=5), ["2026-01-01 09", "2026-01-01 10"])

    def test_daily_keeps_the_newest_of_each_day_and_skips_empty_days(self):
        self.snap("2026-01-01 08", "2026-01-05 08", "2026-01-05 20", "2026-01-09 08")
        self.assertEqual(self.left(daily=2), ["2026-01-05 20", "2026-01-09 08"])

    def test_weekly_uses_monday_weeks_across_new_year(self):
        # Mon 2025-12-29 to Sun 2026-01-04 is one ISO week.
        self.snap("2025-12-28 08", "2025-12-29 08", "2026-01-04 08", "2026-01-05 08")
        self.assertEqual(self.left(weekly=3),
                         ["2025-12-28 08", "2026-01-04 08", "2026-01-05 08"])

    def test_rules_add_up(self):
        self.snap("2026-01-10 08", "2026-01-31 08", "2026-02-01 08", "2026-02-01 09")
        self.assertEqual(self.left(last=2, monthly=2),
                         ["2026-01-31 08", "2026-02-01 08", "2026-02-01 09"])

    def test_each_source_folder_is_counted_separately(self):
        self.snap("2020-01-01 08", source="photos")
        self.snap("2026-01-01 08", "2026-01-02 08")
        self.assertEqual(self.left(last=1), ["photos 2020-01-01 08", "2026-01-02 08"])

    def test_dry_run_and_bad_rules_remove_nothing(self):
        self.snap("2026-01-01 08", "2026-01-02 08")
        self.assertEqual(len(forget(self.repo, {"last": 1}, dry_run=True)[1]), 1)
        for keep in ({}, {"last": 0}, {"last": 1, "daily": -1}):
            with self.subTest(keep=keep), self.assertRaisesRegex(RepoError, "keep rule"):
                forget(self.repo, keep)
        self.assertEqual(len(self.repo.list_snapshots()), 2)


class PruneTest(TempCase):
    def test_deletes_only_what_no_snapshot_uses(self):
        self.write("same", b"shared")
        self.write("a", b"old")
        backup(self.repo, self.source)
        self.write("a", b"new")
        latest, _, _ = backup(self.repo, self.source)
        self.assertEqual(prune(self.repo), (0, 0))

        forget(self.repo, {"last": 1})
        (self.repo.tmp / "leftover").write_bytes(b"12345")
        count, freed = prune(self.repo)
        self.assertEqual(count, 2)
        self.assertGreater(freed, 5)
        self.assertEqual(list(self.repo.tmp.iterdir()), [])
        self.assertEqual(check(self.repo), (1, 2, []))
        self.assertEqual(restore(self.repo, latest, self.root / "out"), (2, []))

    def test_refuses_when_a_snapshot_is_unreadable(self):
        self.write("a", b"1")
        snapshot, _, _ = backup(self.repo, self.source)
        (self.repo.snapshots / f"{snapshot['id']}.json").write_text("{")
        with self.assertRaisesRegex(RepoError, "damaged"):
            prune(self.repo)
        self.assertEqual(len(self.objects()), 1)
