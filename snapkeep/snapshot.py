"""Create snapshots of a folder and restore them."""

import os
import secrets
import stat
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path, PurePath

from .repo import RepoError

# Coarsest file time step in common use (FAT), in nanoseconds.
CLOCK_STEP = 2 * 10**9

# Opening and flushing small files is mostly waiting, so a few threads help even with one CPU.
THREADS = 4


def backup(repo, source, full=False, exclude=()):
    """Snapshot a folder. Returns (snapshot, bytes added, problems).

    Files whose size and modification time match the previous snapshot of the same folder
    are not read again, unless full is set. Files and folders matching an exclude pattern are
    left out: "*.log" matches a name anywhere, "/build" only at the top of the source folder.
    """
    for pattern in exclude:
        if not PurePath(pattern).name:
            raise RepoError(f"exclude pattern '{pattern}' names no file or folder")
    source = Path(source).resolve()
    if not source.is_dir():
        raise RepoError(f"{source} is not a folder")
    if source.is_relative_to(repo.path):
        raise RepoError("the source folder is inside the repository")

    created = datetime.now(timezone.utc)
    paths, files, dirs, problems, added = [], [], [], [], 0
    known = {}
    if not full:
        try:
            known = _unchanged_candidates(repo, source)
        except RepoError as error:
            # An old damaged snapshot must not prevent a new backup.
            problems.append(f"{error}; reading every file")

    def excluded(path):
        # The leading slash lets "/build" match from the top of the source folder.
        rooted = PurePath("/", path.relative_to(source))
        return any(rooted.match(pattern) for pattern in exclude)

    def unreadable(error):
        problems.append(f"{error.filename}: {error.strerror}")

    for folder, subdirs, names in os.walk(source, onerror=unreadable):
        folder = Path(folder)
        keep = []
        for name in sorted(subdirs):
            path = folder / name
            if path == repo.path or excluded(path):
                continue
            if path.is_symlink() or path.is_junction():
                problems.append(f"{path}: link skipped")
                continue
            keep.append(name)
            dirs.append(path.relative_to(source).as_posix())
        subdirs[:] = keep

        paths += [folder / name for name in sorted(names) if not excluded(folder / name)]

    def store(path):
        """Returns (snapshot entry, bytes added, problem); the entry is None on a problem."""
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                return None, 0, f"{path}: not a regular file, skipped"
            name = path.relative_to(source).as_posix()
            digest = known.get((name, info.st_size, info.st_mtime_ns))
            if digest and repo.has(digest):
                size, stored = info.st_size, 0
            else:
                digest, size, stored = repo.add_file(path)
        except OSError as error:
            # A full disk or lost drive hits the repository, not one file: stop there.
            if error.filename is None or Path(error.filename) != path:
                raise
            return None, 0, f"{path}: {error.strerror}"
        return {
            "path": name,
            "size": size,
            "mtime_ns": info.st_mtime_ns,
            "mode": stat.S_IMODE(info.st_mode),
            "sha256": digest,
        }, stored, None

    # map() keeps the order of paths, and cancels the files still waiting if one raises.
    with ThreadPoolExecutor(THREADS) as pool:
        for entry, stored, problem in pool.map(store, paths):
            if problem:
                problems.append(problem)
            else:
                files.append(entry)
                added += stored

    snapshot = {
        "id": f"{created:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}",
        "created": created.isoformat(timespec="microseconds"),
        "source": str(source),
        "dirs": dirs,
        "files": files,
    }
    repo.save_snapshot(snapshot)
    return snapshot, added, problems


def _unchanged_candidates(repo, source):
    """Map (path, size, mtime) to digest from the latest snapshot of this source."""
    previous = [s for s in repo.list_snapshots() if s.get("source") == str(source)]
    if not previous:
        return {}
    # A file edited twice within one clock step keeps its time, so recent times prove nothing.
    started = datetime.fromisoformat(previous[-1]["created"]).timestamp() * 10**9
    return {(f["path"], f["size"], f["mtime_ns"]): f["sha256"]
            for f in previous[-1]["files"] if f["mtime_ns"] < started - CLOCK_STEP}


def diff(old, new):
    """Compare file content. Returns sorted paths as (added, removed, changed)."""
    before, after = ({f["path"]: f["sha256"] for f in s["files"]} for s in (old, new))
    return (sorted(after.keys() - before.keys()),
            sorted(before.keys() - after.keys()),
            sorted(p for p in before.keys() & after.keys() if before[p] != after[p]))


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
