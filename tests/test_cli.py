import contextlib
import io
import os

from snapkeep.__main__ import human, main
from snapkeep.snapshot import backup

from .helpers import TempCase


class CliTest(TempCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_full_workflow(self):
        self.write("notes.txt", b"hello")
        repo, target = self.root / "vault", self.root / "out"
        self.assertEqual(self.run_cli("init", repo)[0], 0)
        self.assertIn("No snapshots", self.run_cli("list", repo)[1])
        code, out, _ = self.run_cli("backup", repo, self.source)
        self.assertEqual(code, 0)
        self.assertIn("1 files", out)
        self.assertIn(str(self.source), self.run_cli("list", repo)[1])
        self.assertEqual(self.run_cli("restore", repo, "latest", target)[0], 0)
        self.assertEqual((target / "notes.txt").read_bytes(), b"hello")

    def test_backup_options(self):
        for name in ("a", "b.log", "c.tmp"):
            os.utime(self.write(name, b"1234"), ns=(10**18, 10**18))
        repo = self.repo.path
        out = self.run_cli("backup", repo, self.source, "-x", "*.log", "--exclude", "*.tmp")[1]
        self.assertIn("1 files", out)
        # Same size and time as before: only --full notices the new content.
        os.utime(self.write("a", b"abcd"), ns=(10**18, 10**18))
        self.assertIn(" 0 B added", self.run_cli("backup", repo, self.source, "-x", "*.*")[1])
        self.assertNotIn(" 0 B added",
                         self.run_cli("backup", repo, self.source, "-x", "*.*", "--full")[1])
        code, _, err = self.run_cli("backup", repo, self.source, "-x", "")
        self.assertEqual(code, 2)
        self.assertIn("exclude pattern", err)

    def test_writers_are_refused_while_locked(self):
        self.write("a", b"1")
        with self.repo.lock():
            code, _, err = self.run_cli("backup", self.repo.path, self.source)
            self.assertEqual(self.run_cli("list", self.repo.path)[0], 0)
        self.assertEqual(code, 2)
        self.assertIn("in use", err)
        self.assertEqual(self.objects(), [])

    def test_diff(self):
        self.write("a", b"1")
        self.write("b", b"1")
        old, _, _ = backup(self.repo, self.source)
        self.write("a", b"2")
        self.write("c", b"1")
        (self.source / "b").unlink()
        backup(self.repo, self.source)
        code, out, _ = self.run_cli("diff", self.repo.path, old["id"], "latest")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(),
                         ["+ c", "- b", "~ a", "1 added, 1 removed, 1 changed"])
        self.assertEqual(self.run_cli("diff", self.repo.path, "nope", "latest")[0], 2)

    def test_errors_exit_2_without_a_traceback(self):
        code, _, err = self.run_cli("list", self.source)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("error: "))

    def test_partial_restore_exits_1(self):
        self.write("a", b"a")
        self.run_cli("backup", self.repo.path, self.source)
        self.objects()[0].write_bytes(b"junk")
        code, out, err = self.run_cli("restore", self.repo.path, "latest", self.root / "out")
        self.assertEqual(code, 1)
        self.assertIn("Restored 0 of 1", out)
        self.assertIn("warning: a:", err)

    def test_check(self):
        self.write("a", b"a")
        repo = self.repo.path
        self.run_cli("backup", repo, self.source)
        code, out, _ = self.run_cli("check", repo)
        self.assertEqual((code, out), (0, "Checked 1 snapshots and 1 objects: 0 problems\n"))
        self.objects()[0].write_bytes(b"junk")
        self.assertEqual(self.run_cli("check", repo)[0], 1)
        self.assertEqual(len(self.objects()), 1)
        code, _, err = self.run_cli("check", repo, "--repair")
        self.assertEqual(code, 1)
        self.assertIn("damaged, removed (a in ", err)
        self.assertEqual(self.objects(), [])

    def test_forget(self):
        self.write("a", b"a")
        repo = self.repo.path
        for _ in range(3):
            self.run_cli("backup", repo, self.source)
        self.assertEqual(self.run_cli("forget", repo)[0], 2)
        code, out, _ = self.run_cli("forget", repo, "--keep-last", "1", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("Would remove 2 snapshots, 1 kept", out)
        self.assertEqual(len(self.repo.list_snapshots()), 3)
        out = self.run_cli("forget", repo, "--keep-last", "1", "--keep-daily", "7")[1]
        self.assertIn("Removed 2 snapshots, 1 kept", out)
        self.assertEqual(len(self.repo.list_snapshots()), 1)

    def test_prune(self):
        self.repo.add_file(self.write("a", b"unused"))
        with self.repo.lock():
            self.assertEqual(self.run_cli("prune", self.repo.path)[0], 2)
        self.assertEqual(len(self.objects()), 1)
        code, out, _ = self.run_cli("prune", self.repo.path)
        self.assertEqual(code, 0)
        self.assertIn("Deleted 1 unused files", out)
        self.assertEqual(self.objects(), [])

    def test_human_sizes(self):
        self.assertEqual([human(n) for n in (0, 1023, 1536, 5 * 1024**4)],
                         ["0 B", "1023 B", "1.5 KB", "5.0 TB"])
