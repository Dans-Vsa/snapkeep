"""Create snapshots of a folder and restore them."""

import os
import secrets
import stat
from datetime import datetime, timezone
from pathlib import Path

from .repo import RepoError


def backup(repo, source):
    """Snapshot a folder. Returns (snapshot, bytes added, problems)."""
    source = Path(source).resolve()
    if not source.is_dir():
        raise RepoError(f"{source} is not a folder")
    if source.is_relative_to(repo.path):
        raise RepoError("the source folder is inside the repository")

    created = datetime.now(timezone.utc)
    files, dirs, problems, added = [], [], [], 0

    def unreadable(error):
        problems.append(f"{error.filename}: {error.strerror}")

    for folder, subdirs, names in os.walk(source, onerror=unreadable):
        folder = Path(folder)
        keep = []
        for name in sorted(subdirs):
            path = folder / name
            if path == repo.path:
                continue
            if path.is_symlink() or path.is_junction():
                problems.append(f"{path}: link skipped")
                continue
            keep.append(name)
            dirs.append(path.relative_to(source).as_posix())
        subdirs[:] = keep

        for name in sorted(names):
            path = folder / name
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    problems.append(f"{path}: not a regular file, skipped")
                    continue
                digest, size, stored = repo.add_file(path)
            except OSError as error:
                # A full disk or lost drive hits the repository, not one file: stop there.
                if error.filename is None or Path(error.filename) != path:
                    raise
                problems.append(f"{path}: {error.strerror}")
                continue
            added += stored
            files.append({
                "path": path.relative_to(source).as_posix(),
                "size": size,
                "mtime_ns": info.st_mtime_ns,
                "mode": stat.S_IMODE(info.st_mode),
                "sha256": digest,
            })

    snapshot = {
        "id": f"{created:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}",
        "created": created.isoformat(timespec="microseconds"),
        "source": str(source),
        "dirs": dirs,
        "files": files,
    }
    repo.save_snapshot(snapshot)
    return snapshot, added, problems


def restore(repo, snapshot, target):
    """Write a snapshot into a new or empty folder. Returns (files restored, problems)."""
    target = Path(target).resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise RepoError(f"{target} already exists and is not an empty folder")
    target.mkdir(parents=True, exist_ok=True)

    for name in snapshot["dirs"]:
        _inside(target, name).mkdir(parents=True, exist_ok=True)

    restored, problems = 0, []
    for entry in snapshot["files"]:
        path = _inside(target, entry["path"])
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            repo.extract(entry["sha256"], path)
            os.utime(path, ns=(entry["mtime_ns"], entry["mtime_ns"]))
            path.chmod(entry["mode"])
        except (OSError, RepoError) as error:
            problems.append(f"{entry['path']}: {error}")
            continue
        restored += 1
    return restored, problems


def _inside(target, name):
    """Resolve a stored path, refusing any that would land outside the target."""
    path = (target / name).resolve()
    if path == target or not path.is_relative_to(target):
        raise RepoError(f"snapshot contains an unsafe path: {name}")
    return path
