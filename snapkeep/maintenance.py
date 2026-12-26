"""Keep a repository healthy: verify it, drop old snapshots, free unused space.

Callers hold repo.lock() around anything here that deletes.
"""

from .repo import DamagedError, RepoError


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
