#!/usr/bin/env python3
"""Real-render acceptance for every studio renderer backend (mission §6.9).

Renders one representative scene per backend through the exact production
entry points (``code_video_isolation.run_native``, ``code_video_svg_render``,
``code_video_manim.render_parameters``, ``code_video_blender.render_parameters``),
then media-gates each output with ``core.ffmpeg_utils.probe_streams``.

Nothing is mocked or stubbed: a missing dependency or failed render is a
failed acceptance.  Every backend is attempted even after an earlier
failure so the report shows the complete picture in one run.

Usage: python scripts/studio_renderer_acceptance.py [output_dir]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ffmpeg_utils import probe_streams  # noqa: E402

# Each entry: renderer id, callable, expected (width, height), min duration.
def _native(out: Path) -> Path:
    from src.code_video_isolation import run_native
    scene = {"kind": "bars", "title": "Renderer acceptance",
             "labels": ["Alpha", "Beta", "Gamma"],
             "values": [3.0, 5.0, 4.0], "seconds": 2}
    return run_native(scene, out / "native.mp4", vertical=True)


def _svg(out: Path) -> Path:
    from src.code_video_svg_render import render_svg
    scene = {"kind": "bars", "title": "Vector bars",
             "labels": ["North", "South"], "values": [7.0, 4.0], "seconds": 2}
    return render_svg(scene, out / "svg.mp4", vertical=True)


def _map(out: Path) -> Path:
    from src.code_video_svg_render import render_map
    scene = {"title": "Acceptance pins", "source": "https://example.org/acceptance",
             "seconds": 2,
             "points": [{"label": "Capital", "lat": 27.2, "lon": 78.0},
                        {"label": "Port", "lat": 19.0, "lon": 72.8}]}
    return render_map(scene, out / "map.mp4")


def _manim(out: Path) -> Path:
    from src.code_video_manim import render_parameters
    spec = {"function": "sine", "amplitude": 1.0, "frequency": 1.5,
            "phase": 0.0, "seconds": 3}
    return render_parameters(spec, out / "manim.mp4", vertical=True)


def _blender(out: Path) -> Path:
    from src.code_video_blender import render_parameters
    spec = {"radius": 3, "cycles": 1, "inclination": 20, "seconds": 3}
    return render_parameters(spec, out / "blender.mp4")


BACKENDS = [
    ("native", _native, (1080, 1920), 1.8),
    ("svg", _svg, (1080, 1920), 1.8),
    ("map", _map, (1920, 1080), 1.8),
    ("manim", _manim, (1080, 1920), 2.8),
    ("blender", _blender, (1920, 1080), 2.8),
]


def run_acceptance(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for name, render, expected_size, min_duration in BACKENDS:
        started = time.monotonic()
        entry = {"renderer": name, "expected_size": list(expected_size)}
        try:
            target = render(out)
            if not Path(target).is_file():
                raise RuntimeError(f"renderer returned non-file: {target!r}")
            info = probe_streams(Path(target))
            entry.update({
                "file": str(target),
                "bytes": Path(target).stat().st_size,
                "width": info.get("width"),
                "height": info.get("height"),
                "duration_seconds": info.get("duration_seconds"),
                "has_video": info.get("has_video"),
                "has_audio": info.get("has_audio"),
            })
            problems = []
            if not info.get("has_video"):
                problems.append("no video stream")
            if info.get("has_audio"):
                problems.append("unexpected audio stream")
            if (info.get("width"), info.get("height")) != expected_size:
                problems.append(
                    f"size {(info.get('width'), info.get('height'))} != {expected_size}")
            if (info.get("duration_seconds") or 0) < min_duration:
                problems.append(
                    f"duration {info.get('duration_seconds')} < {min_duration}")
            if Path(target).stat().st_size <= 0:
                problems.append("empty file")
            entry["problems"] = problems
            entry["status"] = "PASS" if not problems else "FAIL"
        except Exception as exc:  # noqa: BLE001 - acceptance must record any failure
            entry["status"] = "FAIL"
            entry["error"] = f"{type(exc).__name__}: {exc}"
            entry["traceback"] = traceback.format_exc(limit=6)
        entry["wall_seconds"] = round(time.monotonic() - started, 2)
        results.append(entry)
        print(f"[{entry['status']}] {name} "
              f"({entry['wall_seconds']}s) {entry.get('error', '')}", flush=True)
    report = {
        "status": "PASS" if all(r["status"] == "PASS" for r in results) else "FAIL",
        "backends_total": len(results),
        "backends_passed": sum(r["status"] == "PASS" for r in results),
        "results": results,
    }
    (out / "renderer_acceptance_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", nargs="?", default="build/renderer_acceptance",
                        help="directory for rendered clips and the JSON report")
    args = parser.parse_args()
    out = Path(args.output_dir)
    report = run_acceptance(out)
    print(json.dumps({k: report[k] for k in
                      ("status", "backends_total", "backends_passed")}))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
