#!/usr/bin/env python3
"""Run N consecutive V3 sequence renders and emit a JSON evidence report.

Usage:
  STUDIO_CONSECUTIVE_RUNS=3 python scripts/verify_v3_consecutive_runs.py --out artifacts/reliability
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ffmpeg_utils import ffmpeg_bin, probe_streams, tools_available
from core.review_contract import decode_check
from src.code_video_sequence import assemble


def _scenes(duration_seconds: int = 60):
    count = max(1, duration_seconds // 60)
    return [dict(kind="bars", title=f"Run chapter {i+1}", labels=["A", "B"], values=[i + 1, (i % 4) + 2], seconds=60)
            for i in range(count)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("STUDIO_ACCEPTANCE_ARTIFACT_DIR", "artifacts/reliability"))
    ap.add_argument("--runs", type=int, default=int(os.environ.get("STUDIO_CONSECUTIVE_RUNS", "3")))
    ap.add_argument("--duration-seconds", type=int, default=int(os.environ.get("STUDIO_RELIABILITY_DURATION_SECONDS", "60")))
    args = ap.parse_args()
    if args.runs < 3:
        raise SystemExit("STUDIO_CONSECUTIVE_RUNS must be >= 3")
    if args.duration_seconds not in (60, 120, 300):
        # keep bounded/representative
        raise SystemExit("duration-seconds must be one of 60,120,300")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    assert all(tools_available().values()), "FFmpeg and FFprobe required"

    audio = out / "narration.wav"
    subprocess.run([ffmpeg_bin(), "-v", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={args.duration_seconds}", str(audio)],
                   check=True, timeout=max(120, args.duration_seconds))

    scenes = _scenes(args.duration_seconds)
    cache = out / "scene_cache"
    runs = []
    for i in range(1, args.runs + 1):
        output = out / f"run-{i}.mp4"
        assemble(scenes, audio, output, cache)
        info = probe_streams(output)
        decode = decode_check(output, duration_seconds=args.duration_seconds)
        ok = bool(info.get("has_video") and info.get("has_audio") and decode.get("decoded"))
        run = {
            "run": i,
            "output": str(output),
            "bytes": output.stat().st_size,
            "duration_seconds": info.get("duration_seconds"),
            "has_video": info.get("has_video"),
            "has_audio": info.get("has_audio"),
            "decoded": decode.get("decoded"),
            "decode_detail": decode.get("detail"),
            "status": "PASS" if ok else "FAIL",
        }
        runs.append(run)
        print(json.dumps(run, ensure_ascii=False))
        if not ok:
            break

    report = {
        "status": "PASS" if len(runs) == args.runs and all(r["status"] == "PASS" for r in runs) else "FAIL",
        "runs_requested": args.runs,
        "runs_completed": len(runs),
        "duration_seconds": args.duration_seconds,
        "all_passed": all(r["status"] == "PASS" for r in runs),
        "runs": runs,
    }
    (out / "consecutive_reliability_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"summary": report["status"], "runs_completed": len(runs)}, ensure_ascii=False))
    if report["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
