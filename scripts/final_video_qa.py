#!/usr/bin/env python3
"""Independent final-artifact QA for the command line.

Reads nothing but the video plus whatever package files exist next to it, and exits non-zero when the
artifact must not be published. Designed to be dropped into a pipeline step *after* the render, where
the only inputs are the file and the review package -- the production engine's own exit status is
deliberately ignored, since re-checking it is the entire purpose of this script.

    python scripts/final_video_qa.py out/shorts_41.mp4 --package build/job_41
    python scripts/final_video_qa.py out/ep01.mp4 --aspect 16:9 --duration 742 --json-out qa/final.json

Exit codes: 0 publishable, 1 blocked by a critical finding, 2 the tool itself could not run.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.final_video_qa import (FinalQABlocked, assert_publishable, thresholds, validate)  # noqa: E402

PACKAGE_FILES = {
    "production_manifest.json": "manifest",
    "quality_report.json": "quality_report",
    "asset_manifest.json": "asset_manifest",
    "research.json": "research",
    "narration_scenes.json": "narration_scenes",
}


def load_package(package: Path) -> tuple[dict, dict, list, list, dict]:
    """Collect whatever the build left behind. Missing files are absent claims, never assumed claims."""
    manifest, quality, assets, research, narration = {}, {}, [], {}, []
    if not package.is_dir():
        return manifest, quality, assets, research, narration
    for name, role in PACKAGE_FILES.items():
        path = package / name
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"WARNING: {path.name} could not be read: {type(exc).__name__}", file=sys.stderr)
            continue
        if role == "manifest":
            manifest = payload if isinstance(payload, dict) else {}
        elif role == "quality_report":
            quality = payload if isinstance(payload, dict) else {}
        elif role == "asset_manifest":
            assets = payload.get("assets") or []
        elif role == "research":
            research = payload if isinstance(payload, dict) else {}
        elif role == "narration_scenes":
            narration = payload if isinstance(payload, list) else []
    return manifest, quality, assets, research, narration


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Independently validate a final rendered video.")
    parser.add_argument("video", help="path to the rendered artifact")
    parser.add_argument("--package", default=None,
                        help="review-package or build directory (defaults to the video's directory)")
    parser.add_argument("--captions", default=None, help="SRT file to check against the timeline")
    parser.add_argument("--aspect", default=None, help="expected aspect, e.g. 9:16 or 16:9")
    parser.add_argument("--resolution", default=None, help="expected pixel size, e.g. 1080x1920")
    parser.add_argument("--duration", type=float, default=None, help="planned timeline seconds")
    parser.add_argument("--fps", type=float, default=None, help="expected frame rate")
    parser.add_argument("--target-lufs", type=float, default=None,
                        help="declared loudness target; a mismatch blocks only when this is given")
    parser.add_argument("--language", default="", help="declared narration language")
    parser.add_argument("--evidence-dir", default=None, help="where to write evidence (default: <video dir>/qa_independent)")
    parser.add_argument("--json-out", default=None, help="also write the report here")
    parser.add_argument("--scene", type=Path, default=None, help="JSON file holding the scene list")
    parser.add_argument("--quiet", action="store_true", help="only print the verdict line")
    args = parser.parse_args(argv)

    video = Path(args.video)
    if not video.is_file():
        print(f"::error::final video not found: {video}", file=sys.stderr)
        return 2
    package = Path(args.package) if args.package else video.parent
    manifest, quality, assets, research, narration_scenes = load_package(package)

    scenes = manifest.get("scenes") or []
    if args.scene and args.scene.is_file():
        try:
            loaded = json.loads(args.scene.read_text(encoding="utf-8"))
            scenes = loaded.get("scenes", loaded) if isinstance(loaded, dict) else loaded
        except (OSError, ValueError) as exc:
            print(f"WARNING: --scene file unreadable: {exc}", file=sys.stderr)
    if not any(isinstance(row, dict) and "assets" in row for row in scenes) and assets:
        by_scene: dict[int, list] = {}
        for record in assets:
            index = int(record.get("scene") or record.get("scene_index") or 0)
            if index >= 1:
                by_scene.setdefault(index, []).append(record)
        if by_scene:
            scenes = [{**(row if isinstance(row, dict) else {}),
                       "scene_id": str((row or {}).get("scene_id") or f"scene-{position}"),
                       "assets": by_scene.get(position, [])}
                      for position, row in enumerate(scenes, 1)]

    expected = {"aspect": args.aspect, "resolution": args.resolution, "fps": args.fps,
                "duration_seconds": args.duration, "target_lufs": args.target_lufs,
                "target_lufs_declared": args.target_lufs is not None}
    claims = {"language": args.language or manifest.get("language") or "",
              "scenes": scenes, "research": research or manifest.get("research") or {},
              "quality_report": quality, "assets": assets,
              "narration_scenes": narration_scenes,
              "contains_synthetic": (manifest.get("publish") or {}).get("contains_synthetic")}

    report = validate(video, manifest=manifest, captions=args.captions, scenes=scenes,
                      claims=claims, expected={key: value for key, value in expected.items() if value is not None},
                      evidence_dir=args.evidence_dir or (package / "qa_independent"))

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=1, sort_keys=True, default=str), encoding="utf-8")

    if not args.quiet:
        for gate, rows in sorted(report["gates"].items()):
            verdicts = sorted({row["verdict"] for row in rows})
            print(f"{gate:24} {'/'.join(verdicts):28} {len(rows)} finding(s)")
        for row in report["blocking_failures"][:20]:
            where = f" [{row['scene_id']} @ {row['t_start']}s]" if row.get("scene_id") else ""
            print(f"  CRITICAL {row['gate']}{where}: {row['message']}")
        for row in report["warnings"][:10]:
            print(f"  warn     {row['gate']}: {row['message'][:150]}")
        for row in report["unverified"][:10]:
            print(f"  unverified {row['gate']}: {row['message'][:150]}")
        print(f"evidence: {report['evidence_dir']}")
    summary = (f"FINAL-QA {video.name} status={report['status']} publishable={report['publish_allowed']} "
               f"critical={len(report['blocking_failures'])} warnings={len(report['warnings'])} "
               f"unverified={len(report['unverified'])} bound={bool(manifest.get('video', {}).get('sha256'))} "
               f"elapsed={report['elapsed_seconds']}s")
    print(summary)
    if report["overrides_applied"]:
        print("::warning::QA thresholds were relaxed by environment: "
              + json.dumps(report["overrides_applied"], sort_keys=True))
    try:
        assert_publishable(report)
    except FinalQABlocked as exc:
        for reason in exc.reasons[:12]:
            print(f"::error::{reason}", file=sys.stderr)
        print(summary.replace("FINAL-QA", "FINAL-QA BLOCKED"), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
