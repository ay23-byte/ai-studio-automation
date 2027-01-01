#!/usr/bin/env python3
"""Real-render acceptance for every studio renderer backend (mission §6.9).

Renders one representative scene per backend through the exact production
entry points (``code_video_isolation.run_native``, ``code_video_svg_render``,
``code_video_manim.render_parameters``, ``code_video_blender.render_parameters``),
then checks stream metadata, completely decodes each file and independently
measures actual animated pixels with ``src.visual_content_qa.inspect_render``.

Nothing is mocked or stubbed: a missing dependency or failed render is a
failed acceptance.  Every backend is attempted even after an earlier
failure so the report shows the complete picture in one run.

Usage: python scripts/studio_renderer_acceptance.py [output_dir]
"""
from __future__ import annotations

import argparse
import json
import sys
import subprocess
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ffmpeg_utils import ffmpeg_bin, probe_streams  # noqa: E402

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
    # 2 s keeps the software-GL render well inside the job budget.
    spec = {"radius": 3, "cycles": 1, "inclination": 20, "seconds": 2}
    return render_parameters(spec, out / "blender.mp4")


def _character_story(title="The Lighthouse Keeper", language="english",
                     dialogue_text="What a night for a lantern."):
    return {
        "title": title,
        "language": language,
        "age_band": "family",
        "characters": [
            {"id": "mira", "name": "Mira",
             "appearance": {"shape": "tall", "body": "#2f6fb0",
                            "accent": "#f4c542", "eyes": "dot",
                            "accessory": "cap"},
             "origin": "original"},
            {"id": "beacon", "name": "Beacon",
             "appearance": {"shape": "round", "body": "#d97706",
                            "accent": "#7c2d12", "eyes": "line",
                            "accessory": "glasses"},
             "origin": "original"},
        ],
        "environments": [
            {"id": "shore", "style": "day",
             "palette": {"sky": "#7ec8f2", "ground": "#c2b280"},
             "origin": "original"},
        ],
        "scenes": [
            {"id": "s1", "environment_id": "shore",
             "character_ids": ["mira", "beacon"],
             "action": "Mira arrives at the shore", "duration": 3,
             "camera": {"zoom": 1.0}, "beat": "setup",
             "dialogue": {"speaker_id": "mira", "text": dialogue_text}},
            {"id": "s2", "environment_id": "shore",
             "character_ids": ["mira", "beacon"],
             "action": "The beam sweeps the sea", "duration": 3,
             "beat": "resolution"},
        ],
    }


def _narration_wav(target: Path, seconds: float = 3.0, hz: float = 220.0):
    import math
    import struct
    import wave
    rate = 24000
    with wave.open(str(target), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            value = int(11000 * math.sin(2 * math.pi * hz * i / rate))
            frames += struct.pack("<h", value)
        handle.writeframes(bytes(frames))
    return target


def _character(out: Path) -> Path:
    from src.code_video_character import render_story
    audio = _narration_wav(out / "character_narration.wav")
    return render_story(_character_story(), audio, out / "character.mp4",
                        vertical=True)


def _character_hi(out: Path) -> Path:
    # Devanagari rendering (A04 language path) needs a covering font.
    from src.code_video_character import render_story
    audio = _narration_wav(out / "character_hi_narration.wav", hz=330.0)
    return render_story(
        _character_story(title="प्रकाश का रास्ता", language="hindi",
                         dialogue_text="आज रात बहुत अंधेरा है।"),
        audio, out / "character_hi.mp4", vertical=True)


# (name, renderer, expected size, min duration, expects narration audio).
# The character backend muxes the narration track, so it must have audio;
# the silent clip renderers must not.
BACKENDS = [
    ("native", _native, (1080, 1920), 1.8, False),
    ("svg", _svg, (1080, 1920), 1.8, False),
    ("map", _map, (1920, 1080), 1.8, False),
    ("manim", _manim, (1080, 1920), 2.8, False),
    ("blender", _blender, (1920, 1080), 1.8, False),
    ("character", _character, (1080, 1920), 2.8, True),
    ("character_hi", _character_hi, (1080, 1920), 2.8, True),
]


def inspect_delivered_render(target: Path) -> dict:
    """Decode the complete clip and measure rendered motion, not just metadata."""
    from src.visual_content_qa import inspect_render
    subprocess.run([ffmpeg_bin(), "-nostdin", "-v", "error", "-xerror",
                    "-i", str(target), "-f", "null", "-"],
                   check=True, capture_output=True, timeout=600)
    return inspect_render(target, expect_motion=True)


def run_acceptance(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for name, render, expected_size, min_duration, expects_audio in BACKENDS:
        started = time.monotonic()
        entry = {"renderer": name, "expected_size": list(expected_size),
                 "expects_audio": expects_audio}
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
            if expects_audio and not info.get("has_audio"):
                problems.append("missing narration audio stream")
            if not expects_audio and info.get("has_audio"):
                problems.append("unexpected audio stream")
            if (info.get("width"), info.get("height")) != expected_size:
                problems.append(
                    f"size {(info.get('width'), info.get('height'))} != {expected_size}")
            if (info.get("duration_seconds") or 0) < min_duration:
                problems.append(
                    f"duration {info.get('duration_seconds')} < {min_duration}")
            if Path(target).stat().st_size <= 0:
                problems.append("empty file")
            if not problems:
                content = inspect_delivered_render(Path(target))
                entry["content_qa"] = content
                if content.get("status") != "PASS":
                    problems.append("rendered-content QA " + str(content.get("status", "UNVERIFIED"))
                                    + ": " + "; ".join(content.get("failures") or content.get("warnings") or
                                                      ["no passing evidence"]))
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
