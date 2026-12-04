#!/usr/bin/env python3
"""Restore a studio recovery archive into a new directory and drill its contents.

The drill never opens or writes the live workspace. It restores the archive with
``core.studio_backup`` (checksums, bounded extraction, fresh destination), then
reopens the restored SQLite copy read-only to check integrity, relationships,
row counts and every completed asset's recorded checksum, and probes each
restored timeline preview. A JSON report records exactly what was checked.

    python scripts/restore_drill.py --archive recovery.zip --destination /tmp/drill
    python scripts/restore_drill.py --archive recovery.zip --destination /tmp/drill \
        --report /tmp/drill-report.json

Exit codes: 0 every check passed; 2 the archive restored but a check could not
run (for example ffprobe is missing while previews exist); 1 the restore or a
check failed. Exit 2 is not a pass.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_TABLES = ("studio_projects", "project_assets", "timeline_versions", "script_revisions",
           "script_reviews", "videos", "topics", "publish_ledger")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _check(checks: list, name: str, status: str, detail: str) -> None:
    checks.append({"check": name, "status": status, "detail": detail})


def _probe(path: Path) -> dict:
    from core.ffmpeg_utils import probe_streams

    streams = probe_streams(path)
    if not streams.get("has_video"):
        raise ValueError("the preview has no video stream")
    if float(streams.get("duration_seconds") or 0) <= 0:
        raise ValueError("the preview has no positive duration")
    return {"width": streams.get("width"), "height": streams.get("height"),
            "duration_seconds": round(float(streams["duration_seconds"]), 3)}


def run_drill(archive, destination, *, report_path=None) -> dict:
    """Restore the archive into ``destination`` and verify it without live state."""
    from core import studio_backup
    from core.ffmpeg_utils import tools_available

    archive, destination = Path(archive).absolute(), Path(destination).absolute()
    if os.path.lexists(destination):
        raise FileExistsError("The drill requires a new, empty destination directory.")
    checks: list[dict] = []
    report = {"schema_version": 1, "archive": str(archive), "destination": str(destination),
              "live_state_touched": False, "status": "FAIL", "checks": checks}
    receipt = studio_backup.restore_archive(archive, destination)
    report["receipt"] = receipt
    _check(checks, "archive_restore", "PASS",
           f"{receipt['files']} files, {receipt['assets']} assets, {receipt['previews']} previews")

    database = destination / "db" / "studio.sqlite"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        _check(checks, "sqlite_integrity", "PASS" if integrity == [("ok",)] else "FAIL", str(integrity))
        broken = conn.execute("PRAGMA foreign_key_check").fetchall()
        _check(checks, "sqlite_foreign_keys", "PASS" if not broken else "FAIL",
               f"{len(broken)} broken relationships" if broken else "no broken relationships")
        counts, present = {}, [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        for table in _TABLES:
            counts[table] = (conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                             if table in present else None)
        report["row_counts"] = counts
        assets = conn.execute("SELECT id, metadata_json FROM project_assets "
                              "WHERE status='completed'").fetchall()
        previews = conn.execute("SELECT project_id, id FROM timeline_versions").fetchall()

    missing, mismatched = [], []
    for asset_id, raw in assets:
        metadata = json.loads(raw or "{}")
        extension = str(metadata.get("extension") or "")
        path = destination / "build" / "studio_assets" / f"{asset_id}.{extension}"
        if not path.is_file():
            missing.append(str(path.relative_to(destination)))
        elif _sha256(path) != metadata.get("sha256"):
            mismatched.append(str(path.relative_to(destination)))
    _check(checks, "asset_checksums", "PASS" if not missing and not mismatched else "FAIL",
           f"{len(assets)} completed assets verified" if not missing and not mismatched
           else f"missing={missing[:5]} mismatched={mismatched[:5]}")

    preview_files = [path for project, version in previews
                     if (path := destination / "build" / "timeline_previews" / str(project)
                         / f"draft-{version}.mp4").is_file()]
    if not preview_files:
        _check(checks, "preview_probe", "PASS", "no restored timeline preview to probe")
    elif not tools_available().get("ffprobe"):
        _check(checks, "preview_probe", "INCOMPLETE",
               f"ffprobe is unavailable; {len(preview_files)} preview(s) unverified")
    else:
        probed, failures = [], []
        for path in preview_files:
            try:
                probed.append(str(path.relative_to(destination)))
                _probe(path)
            except (OSError, ValueError) as exc:
                failures.append(f"{path.relative_to(destination)}: {exc}")
        _check(checks, "preview_probe", "PASS" if not failures else "FAIL",
               f"{len(probed)} playable preview(s)" if not failures else "; ".join(failures[:5]))

    states = {item["status"] for item in checks}
    report["status"] = "FAIL" if "FAIL" in states else "INCOMPLETE" if "INCOMPLETE" in states else "PASS"
    report["notice"] = ("The drill verifies only this restored snapshot on this machine. It does not "
                        "verify the live installation, off-site retention, encryption, credentials or a "
                        "real disaster recovery, and INCOMPLETE is not a pass.")
    if report_path is not None:
        Path(report_path).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True,
                        help="A new directory; the live workspace is never used.")
    parser.add_argument("--report", type=Path, help="Write the JSON report to this path.")
    args = parser.parse_args(argv)
    try:
        report = run_drill(args.archive, args.destination, report_path=args.report)
    except (OSError, ValueError, sqlite3.DatabaseError) as exc:
        print(json.dumps({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}, sort_keys=True))
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return {"PASS": 0, "INCOMPLETE": 2}.get(report["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
