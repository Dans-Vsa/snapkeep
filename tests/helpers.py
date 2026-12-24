import tempfile
import unittest
from pathlib import Path

from snapkeep.repo import Repo


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        self.repo = Repo.init(self.root / "repo")

    def write(self, name, data):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def objects(self):
        return [p for p in self.repo.objects.rglob("*") if p.is_file()]
