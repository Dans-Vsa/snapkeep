from unittest import mock

from snapkeep.maintenance import check
from snapkeep.repo import Repo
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
