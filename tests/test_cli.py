import contextlib
import io

from snapkeep.__main__ import human, main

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

    def test_human_sizes(self):
        self.assertEqual([human(n) for n in (0, 1023, 1536, 5 * 1024**4)],
                         ["0 B", "1023 B", "1.5 KB", "5.0 TB"])
