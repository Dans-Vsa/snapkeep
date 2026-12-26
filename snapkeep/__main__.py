"""Command line interface."""

import argparse
import sys
from contextlib import nullcontext
from datetime import datetime

from . import __version__
from .maintenance import check, forget, prune
from .repo import Repo, RepoError
from .snapshot import backup, diff, restore

RULES = {
    "last": "the N newest snapshots",
    "daily": "the newest snapshot of each of the last N days that have one",
    "weekly": "the newest snapshot of each of the last N weeks that have one",
    "monthly": "the newest snapshot of each of the last N months that have one",
}


def human(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def cmd_init(args):
    print(f"Created repository {Repo.init(args.repo).path}")


def cmd_backup(args):
    repo = Repo.open(args.repo)
    with repo.lock():
        snapshot, added, problems = backup(
            repo, args.source, full=args.full, exclude=args.exclude)
    total = sum(f["size"] for f in snapshot["files"])
    print(f"Snapshot {snapshot['id']}: {len(snapshot['files'])} files, "
          f"{human(total)}, {human(added)} added")
    return report(problems)


def cmd_list(args):
    snapshots = Repo.open(args.repo).list_snapshots()
    if not snapshots:
        print("No snapshots yet")
    for s in snapshots:
        print(describe(s))


def describe(s):
    when = datetime.fromisoformat(s["created"]).astimezone()
    size = human(sum(f["size"] for f in s["files"]))
    return f"{s['id']}  {when:%Y-%m-%d %H:%M}  {len(s['files']):>6} files  {size:>9}  {s['source']}"


def cmd_diff(args):
    repo = Repo.open(args.repo)
    added, removed, changed = diff(repo.find_snapshot(args.old), repo.find_snapshot(args.new))
    for mark, paths in (("+", added), ("-", removed), ("~", changed)):
        for path in paths:
            print(f"{mark} {path}")
    print(f"{len(added)} added, {len(removed)} removed, {len(changed)} changed")


def cmd_restore(args):
    repo = Repo.open(args.repo)
    snapshot = repo.find_snapshot(args.snapshot)
    restored, problems = restore(repo, snapshot, args.target)
    print(f"Restored {restored} of {len(snapshot['files'])} files from {snapshot['id']}")
    return report(problems)


def cmd_check(args):
    repo = Repo.open(args.repo)
    with repo.lock() if args.repair else nullcontext():
        snapshots, objects, problems = check(repo, repair=args.repair)
    print(f"Checked {snapshots} snapshots and {objects} objects: {len(problems)} problems")
    return report(problems)


def cmd_forget(args):
    rules = {rule: getattr(args, rule) for rule in RULES if getattr(args, rule) is not None}
    repo = Repo.open(args.repo)
    with repo.lock():
        kept, removed = forget(repo, rules, dry_run=args.dry_run)
    for s in removed:
        print(f"- {describe(s)}")
    print(f"{'Would remove' if args.dry_run else 'Removed'} {len(removed)} snapshots, "
          f"{len(kept)} kept")
    if removed and not args.dry_run:
        print("Run prune to free their space")


def cmd_prune(args):
    repo = Repo.open(args.repo)
    with repo.lock():
        count, freed = prune(repo)
    print(f"Deleted {count} unused files, {human(freed)} freed")


def report(problems):
    for problem in problems:
        print(f"warning: {problem}", file=sys.stderr)
    return 1 if problems else 0


def build_parser():
    parser = argparse.ArgumentParser(prog="snapkeep", description="Deduplicated folder snapshots.")
    parser.add_argument("--version", action="version", version=f"snapkeep {__version__}")
    commands = parser.add_subparsers(required=True, metavar="command")

    def command(name, run, help, *arguments):
        sub = commands.add_parser(name, help=help, description=help)
        sub.add_argument("repo", help="repository folder")
        for argument, text in arguments:
            sub.add_argument(argument, help=text)
        sub.set_defaults(run=run)
        return sub

    command("init", cmd_init, "create an empty repository")
    sub = command("backup", cmd_backup, "take a snapshot of a folder",
                  ("source", "folder to back up"))
    sub.add_argument("-x", "--exclude", metavar="PATTERN", action="append", default=[],
                     help="leave out matching files and folders, such as '*.log' or '/build' "
                          "(repeatable)")
    sub.add_argument("--full", action="store_true",
                     help="read every file, even if its size and time have not changed")
    command("list", cmd_list, "show all snapshots, oldest first")
    command("diff", cmd_diff, "show which files differ between two snapshots",
            ("old", "snapshot id, unique id prefix, or 'latest'"),
            ("new", "snapshot to compare it with"))
    command("restore", cmd_restore, "write a snapshot into a new or empty folder",
            ("snapshot", "snapshot id, unique id prefix, or 'latest'"),
            ("target", "folder to restore into"))
    sub = command("check", cmd_check, "read the whole repository back and report damage")
    sub.add_argument("--repair", action="store_true",
                     help="delete damaged objects so that the next backup stores them again")
    sub = command("forget", cmd_forget, "delete old snapshots, keeping those the rules select")
    for rule, text in RULES.items():
        sub.add_argument(f"--keep-{rule}", dest=rule, metavar="N", type=int, help=f"keep {text}")
    sub.add_argument("--dry-run", action="store_true",
                     help="show what would be removed without removing it")
    command("prune", cmd_prune, "free the space of content no snapshot uses")
    return parser


def main(argv=None):
    # File names may hold characters the console cannot show; never crash on them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    args = build_parser().parse_args(argv)
    try:
        return args.run(args) or 0
    except (RepoError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
