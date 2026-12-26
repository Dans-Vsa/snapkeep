"""Keep a repository healthy: verify it, drop old snapshots, free unused space.

Callers hold repo.lock() around anything here that deletes.
"""

from datetime import datetime

from .repo import DamagedError, RepoError

# Snapshots sharing a formatted date belong to the same period.
PERIODS = {"daily": "%Y-%m-%d", "weekly": "%G-W%V", "monthly": "%Y-%m"}


def check(repo, repair=False):
    """Read every object back. Returns (snapshots read, objects read, problems).

    repair deletes damaged objects. They are useless, but while they exist a backup takes
    their content for stored; once gone, the next backup of the same content stores it again.
    """
    snapshots, problems = repo.read_snapshots()
    users = {}
    for snapshot in snapshots:
        for entry in snapshot["files"]:
            users.setdefault(entry["sha256"], []).append(f"{entry['path']} in {snapshot['id']}")

    digests = sorted(users.keys() | set(repo.list_objects()))
    for digest in digests:
        try:
            repo.verify(digest)
        except (RepoError, OSError) as error:
            problem = str(error)
            # Only proven damage is removed: a failed read may work next time.
            if repair and isinstance(error, DamagedError):
                repo.remove_object(digest)
                problem += ", removed"
            affected = users.get(digest, ["not used by any snapshot"])
            more = f" and {len(affected) - 1} more" if len(affected) > 1 else ""
            problems.append(f"{problem} ({affected[0]}{more})")
    return len(snapshots), len(digests), problems


def forget(repo, keep, dry_run=False):
    """Delete snapshots no rule keeps. Returns (kept, removed), oldest first.

    keep maps "last", "daily", "weekly" or "monthly" to a count. "daily": 7 keeps the newest
    snapshot of each of the last 7 days that have one. Rules apply to each source folder
    separately, and a snapshot stays if any rule keeps it.
    """
    if not keep or min(keep.values()) < 1:
        raise RepoError("give at least one keep rule, each with a count of 1 or more")
    snapshots = repo.list_snapshots()
    newest = {}
    for snapshot in reversed(snapshots):
        when = datetime.fromisoformat(snapshot["created"]).astimezone()
        for rule in keep:
            period = snapshot["id"] if rule == "last" else when.strftime(PERIODS[rule])
            newest.setdefault((snapshot["source"], rule), {}).setdefault(period, snapshot["id"])
    keep_ids = {id for (_, rule), periods in newest.items()
                for id in list(periods.values())[:keep[rule]]}

    kept = [s for s in snapshots if s["id"] in keep_ids]
    removed = [s for s in snapshots if s["id"] not in keep_ids]
    if not dry_run:
        for snapshot in removed:
            repo.remove_snapshot(snapshot["id"])
    return kept, removed


def prune(repo):
    """Delete objects no snapshot uses and leftovers of interrupted writes.

    Returns (files deleted, bytes freed). Refuses to run if a snapshot cannot be read,
    because the objects it needs would look unused.
    """
    used = {f["sha256"] for s in repo.list_snapshots() for f in s["files"]}
    count = freed = 0
    for digest in repo.list_objects():
        if digest not in used:
            freed += repo.remove_object(digest)
            count += 1
    # The lock is held, so no temporary file belongs to a running command.
    for path in list(repo.tmp.iterdir()):
        freed += path.stat().st_size
        path.unlink()
        count += 1
    return count, freed
