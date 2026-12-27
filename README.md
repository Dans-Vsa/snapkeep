# snapkeep

[![CI](https://github.com/Dans-Vsa/snapkeep/actions/workflows/ci.yml/badge.svg)](https://github.com/Dans-Vsa/snapkeep/actions/workflows/ci.yml)

Back up a folder as many times as you like without storing the same file twice.

snapkeep takes snapshots of a folder into a repository on any drive. Each file's content is
compressed and stored once, named by its SHA-256 hash, so a new snapshot only costs the space of
what changed. Every restore checks each file against its hash. It is a small command line tool
written with the Python standard library only.

## Features

- [x] Create a repository, take snapshots, list them, restore them
- [x] Deduplication across files, folders and snapshots
- [x] Verified restore: damaged content is reported, never written out as if it were fine
- [x] Safe writes: an interrupted backup leaves earlier snapshots intact
- [x] Fast repeat backups: files with the same size and time are not read again
- [x] Exclude files and folders by pattern
- [x] Compare two snapshots
- [x] Check a whole repository and repair damaged content
- [x] Retention rules for old snapshots, and freeing the space they used
- [x] Locking, so two commands cannot change a repository at the same time
- [x] First backups store several files at a time
- [x] CI on Linux and Windows, see the [changelog](CHANGELOG.md)

## Tech stack

Python 3.12+, standard library only (`hashlib`, `zlib`, `argparse`, `unittest`).

## Setup

```powershell
git clone https://github.com/Dans-Vsa/snapkeep.git
cd snapkeep
python -m venv .venv
.\.venv\Scripts\pip.exe install -e .
```

On Linux or macOS use `.venv/bin/` instead of `.\.venv\Scripts\`.

## Usage

```powershell
.\.venv\Scripts\snapkeep.exe init D:\vault
.\.venv\Scripts\snapkeep.exe backup D:\vault C:\Users\me\Documents
.\.venv\Scripts\snapkeep.exe list D:\vault
.\.venv\Scripts\snapkeep.exe restore D:\vault latest C:\restored
```

`restore` accepts `latest`, a snapshot id, or the start of an id. It only writes into a new or
empty folder, so it cannot overwrite your files.

### Exclude files

```powershell
.\.venv\Scripts\snapkeep.exe backup D:\vault C:\Users\me\code -x node_modules -x "*.log" -x "/build"
```

| Pattern | Leaves out |
|---------|------------|
| `*.log` | every file or folder whose name ends in `.log` |
| `docs/tmp` | every `tmp` directly inside a `docs` folder |
| `/build` | `build` at the top of the backed up folder only |

An excluded folder is left out with everything in it. Patterns are not remembered: pass them on
every backup. Case matters on Linux and macOS, not on Windows.

### Compare snapshots

```powershell
.\.venv\Scripts\snapkeep.exe diff D:\vault 20261224 latest
```

```text
+ notes/new.txt
- old.txt
~ report.docx
1 added, 1 removed, 1 changed
```

Only file content is compared, so a file with just a new date is not listed.

### Repeat backups

A file is skipped when its size and modification time match the latest snapshot of the same folder
and its content is still in the repository. Files modified less than two seconds before that
snapshot are always read again. Use `backup --full` to read everything, for example after a tool
changed files but kept their dates.

### Remove old snapshots

```powershell
.\.venv\Scripts\snapkeep.exe forget D:\vault --keep-last 3 --keep-daily 7 --keep-monthly 12 --dry-run
.\.venv\Scripts\snapkeep.exe forget D:\vault --keep-last 3 --keep-daily 7 --keep-monthly 12
.\.venv\Scripts\snapkeep.exe prune D:\vault
```

| Rule | Keeps |
|------|-------|
| `--keep-last N` | the N newest snapshots |
| `--keep-daily N` | the newest snapshot of each of the last N days that have one |
| `--keep-weekly N` | the same for weeks, starting on Monday |
| `--keep-monthly N` | the same for months |

A snapshot stays if any rule keeps it. Each backed up folder is counted separately, so frequent
backups of one folder never push out those of another. `forget` only deletes snapshot files;
`prune` then deletes the content no remaining snapshot uses. Neither can be undone.

### Check the repository

```powershell
.\.venv\Scripts\snapkeep.exe check D:\vault
```

`check` reads all stored content back and names the files that are damaged or missing. A normal
backup does not notice damage in content it already has. If `check` finds any, run it with
`--repair` to delete the damaged content, then back up again: files that still exist unchanged in
the source folder are stored again, which also heals older snapshots.

If a snapshot file itself is damaged, `list`, `restore`, `forget` and `prune` stop and name it.
Delete that file to continue without that snapshot.

### Exit codes

| Exit code | Meaning |
|-----------|---------|
| 0 | Everything worked |
| 1 | Finished, but some files were skipped, damaged or missing (listed as warnings) |
| 2 | Nothing useful was done (the error says why) |

## Limits

- Backups are **not encrypted**. Anyone who can read the repository can read your files.
- Symbolic links and junctions are skipped with a warning.
- Files that another program has locked are skipped with a warning.
- Permissions are limited to the basic mode bits; owners and ACLs are not saved.

## How it is stored

```text
vault/
  config.json            repository format version
  objects/ab/cdef...     zlib-compressed file content, named by SHA-256
  snapshots/<id>.json    file list with sizes, times and hashes
  tmp/                   files being written
  lock                   empty file, locked while a command changes the repository
```

## Project structure

```text
snapkeep/
  repo.py        objects and snapshot files on disk
  snapshot.py    backup, diff and restore
  maintenance.py check, forget and prune
  __main__.py    command line
tests/           unittest suite
.github/         CI workflow
```

## Tests

```powershell
python -m unittest
```

CI runs the tests on Linux and Windows with Python 3.12 and 3.14, then backs up, checks and
restores this repository with the installed command.

## License

MIT
