#!/usr/bin/env python3
"""Phase 1 reliability evidence smoke (no real production acceptance).

Runs safe, local checks for:
- V3 disk-preflight rejection (resource exhaustion guard)
- V2 disk-preflight rejection
- scene-cache prune dry-run/real cleanup behavior

Emits a JSON report for workflow artifact evidence.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.code_video_sequence import _preflight_disk_space, prune_scene_cache
from src.production_v2.deps import _disk_space


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=os.environ.get("STUDIO_PHASE1_EVIDENCE_DIR", "artifacts/phase1-evidence"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    report = {"status": "PASS", "checks": []}

    # V3 disk preflight
    try:
        _preflight_disk_space(out, min_free_gb=10**9)
        report["checks"].append({"name": "v3_disk_preflight_rejects_insufficient_space", "status": "FAIL", "detail": "expected rejection"})
        report["status"] = "FAIL"
    except Exception as exc:
        report["checks"].append({"name": "v3_disk_preflight_rejects_insufficient_space", "status": "PASS", "error_type": type(exc).__name__})

    # V2 disk preflight
    with tempfile.TemporaryDirectory() as td:
        dep = _disk_space(Path(td), fail_gb=10**9)
        ok = dep.get("status") == "FAIL" and "free" in dep.get("detail","")
        report["checks"].append({"name": "v2_disk_preflight_rejects_insufficient_space", "status": "PASS" if ok else "FAIL", "detail": dep})

    # Cache prune dry-run / real cleanup
    with tempfile.TemporaryDirectory() as td:
        cache = Path(td)
        old = cache / "old.mp4"
        old.write_bytes(b"0123456789")
        stale = cache / ".cache-receipt-stale.json"
        stale.write_bytes(b"{}")
        os.utime(old, (0, 0))
        os.utime(stale, (0, 0))
        dry = prune_scene_cache(cache, max_age_days=1, max_bytes=1, dry_run=True)
        dry_ok = dry["deleted"] >= 1 and old.exists() and stale.exists()
        real = prune_scene_cache(cache, max_age_days=1, max_bytes=1, dry_run=False)
        real_ok = real["deleted"] >= 1 and (not old.exists()) and (not stale.exists())
        report["checks"].append({
            "name": "scene_cache_prune_dry_run_and_cleanup",
            "status": "PASS" if (dry_ok and real_ok) else "FAIL",
            "dry_run": dry,
            "real": real,
            "dry_run_kept_files": dry_ok,
            "real_deleted_files": real_ok,
        })

    # Concurrency/changed-config/missing-artifact/interrupted-resume are covered
    # by ffmpeg-backed tests in the workflow (reported separately).
    report["notes"] = [
        "This is a Phase 1 evidence smoke report, not a real production acceptance run.",
        "FFmpeg-backed concurrency/changed-config/missing-artifact/interrupted-resume cases are executed as separate workflow test steps.",
    ]

    if any(c["status"] != "PASS" for c in report["checks"]):
        report["status"] = "FAIL"

    report_path = out / "phase1_evidence_smoke.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if report["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
