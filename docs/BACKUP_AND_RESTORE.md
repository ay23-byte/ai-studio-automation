# Backup, restore and recovery drill

This document covers the **local** workspace backup for projects, assets, timeline
versions and previews. It does not cover provider accounts, OAuth tokens, GitHub
Actions state or YouTube. Nothing here uploads, publishes or calls a paid provider.

## What an archive contains

`core/studio_backup.py` snapshots the SQLite database and the media it references:

- `db/studio.sqlite` — a consistent SQLite snapshot taken with `db.snapshot_database`.
- `build/studio_assets/<asset-id>.<ext>` — completed project assets.
- `build/timeline_previews/<project>/draft-<version>.mp4` — rendered draft previews that exist on disk.

It deliberately excludes `.env`, credentials and anything outside those paths. The
archive is a plain ZIP (stored, not encrypted) with a `manifest.json` carrying the
byte count and SHA-256 of every entry.

## Create, verify, restore

```bash
python scripts/studio_backup.py create  /path/to/workspace-2026-12-04.zip
python scripts/studio_backup.py verify  /path/to/workspace-2026-12-04.zip
python scripts/studio_backup.py restore /path/to/workspace-2026-12-04.zip /path/to/isolated-restore
```

- `create` refuses an existing destination and refuses an asset whose checksum changed
  during the copy.
- `verify` extracts into a temporary directory, checks the manifest, entry set, sizes,
  SHA-256 values, the SQLite integrity/foreign-key checks and the database-to-media
  relationship, then discards the copy.
- `restore` does the same verified extraction and only then moves the result into a
  **new** directory. It never writes into the live workspace and never overwrites an
  existing path.

Restoring is not the same as recovering: the restored copy is a separate tree you must
inspect and point future tooling at deliberately. Do not copy a restored tree over a
live workspace while anything may still be writing.

## Recovery drill

```bash
python scripts/restore_drill.py --archive workspace.zip --destination /tmp/drill \
    --report /tmp/drill-report.json
```

`scripts/restore_drill.py` performs an independent, repeatable drill:

1. restores the archive into a fresh directory (refusing an existing one);
2. reopens the restored `db/studio.sqlite` **read-only** and runs `PRAGMA integrity_check`
   and `PRAGMA foreign_key_check`;
3. counts rows in the project, timeline, script, video, topic and publish-ledger tables;
4. re-hashes every completed asset and compares it with the checksum recorded in the database;
5. probes every restored preview with ffprobe for a video stream and positive duration;
6. writes a JSON report with one status per check.

Exit codes: `0` every check passed, `2` the archive restored but a check could not run
(for example ffprobe is missing while previews exist), `1` the restore or a check failed.
**`INCOMPLETE` is not a pass.**

What the drill proves, and does not:

- It proves this archive can be opened and its recorded rows, assets and previews match
  on this machine at this time.
- It does not prove off-site retention, encryption at rest or in transit, credential or
  `.env` recovery, provider re-authentication, YouTube channel recovery, or that the
  live installation is restorable after a real disaster.
- It is not a substitute for running a drill against your real workspace from a separate
  machine and recording the commit, archive hash, report and operator.

Record drill evidence as: commit, archive SHA-256, destination, report path, operator and
date. Keep the archive and report; do not describe a test fixture or CI run as a
production disaster-recovery exercise.

## Tests

`tests/test_studio_backup.py` covers archive creation, verification and isolated restore,
including tampered archives, changed assets and refusal of existing paths.
`tests/test_restore_drill.py` covers the drill report, row counts, asset re-hashing,
a refused existing destination, a tampered archive, the `INCOMPLETE` ffprobe path and a
restored preview that is probed playable when FFmpeg is installed.

These tests use fixtures and temporary directories. CI running them is code verification,
not evidence that a production backup exists or can be restored.
