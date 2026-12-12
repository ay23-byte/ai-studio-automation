#!/usr/bin/env python3
"""Safely prune V3 scene-cache files (opt-in maintenance entrypoint).

This removes only known cache artifacts (*.mp4, *.mp4.receipt.json, stale
.cache-receipt-*.json temp files) inside the given cache directory.
It never touches files outside the cache dir and never removes kept targets.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.code_video_sequence import prune_scene_cache


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cache-dir", default=os.environ.get("STUDIO_SCENE_CACHE_DIR", ".cache/code_video/scenes"))
    ap.add_argument("--max-gb", type=float, default=float(os.environ.get("STUDIO_SCENE_CACHE_MAX_GB", "5")))
    ap.add_argument("--max-age-days", type=int, default=int(os.environ.get("STUDIO_SCENE_CACHE_MAX_AGE_DAYS", "14")))
    ap.add_argument("--dry-run", action="store_true", help="Report what would be removed without deleting.")
    args = ap.parse_args()
    report = prune_scene_cache(
        args.cache_dir,
        max_bytes=int(args.max_gb * 1024**3),
        max_age_days=args.max_age_days,
        keep=None,
        dry_run=args.dry_run,
    )
    report["cache_dir"] = str(Path(args.cache_dir))
    report["dry_run"] = args.dry_run
    report["max_gb"] = args.max_gb
    report["max_age_days"] = args.max_age_days
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
