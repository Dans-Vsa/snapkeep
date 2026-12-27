"""On-disk repository: compressed objects named by SHA-256, plus JSON snapshots."""

import hashlib
import json
import os
import re
import tempfile
import threading
import zlib
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

FORMAT = 1
CHUNK = 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}")


class RepoError(Exception):
    """A problem the user can act on; shown without a traceback."""


class DamagedError(RepoError):
    """A stored object whose content no longer matches its hash."""


class Repo:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.objects = self.path / "objects"
        self.snapshots = self.path / "snapshots"
        self.tmp = self.path / "tmp"
        self._publish = threading.Lock()

    @classmethod
    def init(cls, path):
        repo = cls(path)
        if repo.path.exists() and (not repo.path.is_dir() or any(repo.path.iterdir())):
            raise RepoError(f"{repo.path} already exists and is not an empty folder")
        for folder in (repo.objects, repo.snapshots, repo.tmp):
            folder.mkdir(parents=True)
        repo._write_json(repo.path / "config.json", {"format": FORMAT})
        return repo

    @classmethod
    def open(cls, path):
        repo = cls(path)
        try:
            config = json.loads((repo.path / "config.json").read_text("utf-8"))
            found = config["format"]
        except (OSError, ValueError, KeyError, TypeError):
            raise RepoError(f"{repo.path} is not a snapkeep repository") from None
        if found != FORMAT:
            raise RepoError(f"repository format {found} is not supported (expected {FORMAT})")
        return repo

    @contextmanager
    def lock(self):
        """Hold the repository for one writer. The system releases the lock if we crash."""
        with open(self.path / "lock", "ab") as file:
            try:
                if fcntl:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            except (BlockingIOError, PermissionError):
                raise RepoError(f"{self.path} is in use by another snapkeep command") from None
            try:
                yield
            finally:
                if not fcntl:
                    msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

    def add_file(self, source):
        """Store a file's content. Returns (digest, size, bytes added to the repository).

        Safe to call from several threads.
        """
        sha, size, packer = hashlib.sha256(), 0, zlib.compressobj()
        with open(source, "rb") as src, self._temp_file() as (out, temp):
            while chunk := self._read(src):
                sha.update(chunk)
                size += len(chunk)
                out.write(packer.compress(chunk))
            out.write(packer.flush())
            digest = sha.hexdigest()
            final = self._object_path(digest)
            if final.exists():
                return digest, size, 0
            final.parent.mkdir(exist_ok=True)
            stored = out.tell()
            self._flush(out)
            # Another thread may have stored the same content since the check above.
            with self._publish:
                if final.exists():
                    return digest, size, 0
                os.replace(temp, final)
        return digest, size, stored

    def has(self, digest):
        return self._object_path(digest).exists()

    def extract(self, digest, target):
        """Write an object to target, which must not exist. A damaged object leaves no file."""
        with open(target, "xb") as out:
            try:
                for data in self._unpack(digest):
                    out.write(data)
            except BaseException:
                out.close()
                os.unlink(target)
                raise

    def verify(self, digest):
        """Read an object back; raises RepoError if it is missing or damaged."""
        for _ in self._unpack(digest):
            pass

    def list_objects(self):
        """Digests of all stored objects."""
        return [path.parent.name + path.name for path in self.objects.glob("*/*")
                if DIGEST.fullmatch(path.parent.name + path.name)]

    def remove_object(self, digest):
        """Delete an object. Returns the bytes freed."""
        path = self._object_path(digest)
        size = path.stat().st_size
        path.unlink()
        return size

    def save_snapshot(self, snapshot):
        self._write_json(self.snapshots / f"{snapshot['id']}.json", snapshot)

    def remove_snapshot(self, id):
        (self.snapshots / f"{id}.json").unlink()

    def list_snapshots(self):
        """All snapshots, oldest first. Raises RepoError if any of them is damaged."""
        snapshots, problems = self.read_snapshots()
        if problems:
            raise RepoError(problems[0])
        return snapshots

    def read_snapshots(self):
        """Returns (readable snapshots, oldest first, and problems with the others)."""
        found, problems = [], []
        # Not glob(): it hides a missing or unreadable folder, and prune would then see
        # every object as unused.
        for file in sorted(self.snapshots.iterdir()):
            if file.suffix != ".json":
                continue
            try:
                snapshot = json.loads(file.read_text("utf-8"))
                valid = (snapshot["id"] == file.stem and isinstance(snapshot["created"], str)
                         and all(DIGEST.fullmatch(f["sha256"]) for f in snapshot["files"]))
            except (ValueError, KeyError, TypeError):
                valid = False
            if valid:
                found.append(snapshot)
            else:
                problems.append(f"snapshot file {file} is damaged")
        return sorted(found, key=lambda s: s["created"]), problems

    def find_snapshot(self, ref):
        """Look a snapshot up by 'latest', full id, or unique id prefix."""
        snapshots = self.list_snapshots()
        if ref == "latest":
            if not snapshots:
                raise RepoError("the repository has no snapshots")
            return snapshots[-1]
        matches = [s for s in snapshots if s["id"].startswith(ref)]
        if len(matches) != 1:
            problem = "matches several snapshots" if matches else "matches no snapshot"
            raise RepoError(f"'{ref}' {problem}")
        return matches[0]

    def _unpack(self, digest):
        """Yield an object's content in chunks; raises at the end if the hash does not match."""
        try:
            packed = open(self._object_path(digest), "rb")
        except FileNotFoundError:
            raise RepoError(f"object {digest[:12]} is missing") from None
        sha, unpacker = hashlib.sha256(), zlib.decompressobj()
        with packed:
            try:
                while chunk := packed.read(CHUNK):
                    # Bounded output, so a highly compressible file cannot fill the memory.
                    while chunk:
                        data = unpacker.decompress(chunk, CHUNK)
                        sha.update(data)
                        yield data
                        chunk = unpacker.unconsumed_tail
                data = unpacker.flush()
            except zlib.error:
                raise DamagedError(f"object {digest[:12]} is damaged") from None
        sha.update(data)
        yield data
        if sha.hexdigest() != digest:
            raise DamagedError(f"object {digest[:12]} is damaged")

    @staticmethod
    def _read(src):
        try:
            return src.read(CHUNK)
        except OSError as error:
            # Failed reads carry no file name; add it so callers can tell source from repository.
            raise OSError(error.errno, error.strerror, src.name) from error

    def _object_path(self, digest):
        # Digests also come from snapshot files, so they must not be able to form a path.
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise RepoError("snapshot contains an invalid object name")
        return self.objects / digest[:2] / digest[2:]

    def _write_json(self, final, data):
        with self._temp_file() as (out, temp):
            out.write(json.dumps(data, indent=1).encode())
            self._flush(out)
            os.replace(temp, final)

    @contextmanager
    def _temp_file(self):
        fd, temp = tempfile.mkstemp(dir=self.tmp)
        try:
            with open(fd, "wb") as out:
                yield out, temp
        finally:
            Path(temp).unlink(missing_ok=True)

    @staticmethod
    def _flush(out):
        """Force a temporary file to disk, so that renaming it never exposes half a file."""
        out.flush()
        os.fsync(out.fileno())
        out.close()
