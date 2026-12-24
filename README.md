# snapkeep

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
- [ ] Skip unchanged files, exclude patterns, compare snapshots
- [ ] Check a whole repository, retention rules, free unused space
- [ ] CI, changelog, v1.0.0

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

| Exit code | Meaning |
|-----------|---------|
| 0 | Everything worked |
| 1 | Finished, but some files were skipped or damaged (listed as warnings) |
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
```

## Project structure

```text
snapkeep/
  repo.py        objects and snapshot files on disk
  snapshot.py    backup and restore
  __main__.py    command line
tests/           unittest suite
```

## Tests

```powershell
python -m unittest
```

## License

MIT
