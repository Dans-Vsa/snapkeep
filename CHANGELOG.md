# Changelog

## 1.0.0 - 2026-12-27

First release.

- `init`, `backup`, `list` and `restore` with content stored once, compressed and named by SHA-256
- Every restored file is checked against its hash
- Repeat backups skip files whose size and time are unchanged; `--full` reads everything
- `--exclude` patterns for files and folders
- `diff` to compare two snapshots
- `check` to verify a whole repository, with `--repair` to remove damaged content
- `forget` with last, daily, weekly and monthly keep rules, and `prune` to free the space
- A lock that stops two commands from changing a repository at the same time
- Files are stored on four threads, which makes first backups of many small files faster
