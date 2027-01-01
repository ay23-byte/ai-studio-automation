"""Harness tests for the §6.9 renderer acceptance runner.

The real renders are executed by the ``renderer-acceptance`` CI job; these
tests verify the harness contract itself: scene specifications match the
production validators, all five required backends are covered, and failures
are aggregated honestly instead of aborting the report.
"""
from __future__ import annotations

import json

import pytest

from scripts.studio_renderer_acceptance import BACKENDS, run_acceptance


# §6.9 required renderers plus the Phase 3 character backend (§6.7);
# character_hi additionally proves the Devanagari (Hindi) text path.
REQUIRED_BACKENDS = {"native", "svg", "map", "manim", "blender", "character"}
OPTIONAL_BACKENDS = {"character_hi"}


def test_backends_cover_every_required_renderer():
    names = {name for name, *_ in BACKENDS}
    assert REQUIRED_BACKENDS <= names
    assert names <= REQUIRED_BACKENDS | OPTIONAL_BACKENDS


def test_scene_specs_pass_production_validators():
    # Native/SVG scenes share the V3 validator.
    from core.code_video_v3 import validate as validate_v3
    from src.code_video_manim import validate_parameters as validate_manim
    from src.code_video_blender import validate_parameters as validate_blender

    v3_scene = {"kind": "bars", "title": "Renderer acceptance",
                "labels": ["Alpha", "Beta", "Gamma"],
                "values": [3.0, 5.0, 4.0], "seconds": 2}
    validate_v3(v3_scene)

    validate_manim({"function": "sine", "amplitude": 1.0, "frequency": 1.5,
                    "phase": 0.0, "seconds": 3})
    validate_blender({"radius": 3, "cycles": 1, "inclination": 20,
                      "seconds": 3})

    # Map scenes are validated by the map frame builder (pure XML, no cairo).
    from src.code_video_map import frame_svg as map_frame
    scene = {"title": "Acceptance pins", "source": "https://example.org/acceptance",
             "seconds": 2,
             "points": [{"label": "Capital", "lat": 27.2, "lon": 78.0},
                        {"label": "Port", "lat": 19.0, "lon": 72.8}]}
    assert "<svg" in map_frame(scene, 0.5)


def test_svg_scene_renders_pure_frame_without_cairo():
    from src.code_video_svg import frame_svg
    scene = {"kind": "bars", "title": "Vector bars",
             "labels": ["North", "South"], "values": [7.0, 4.0], "seconds": 2}
    frame = frame_svg(scene, 0.5, vertical=True)
    assert frame.startswith("<svg") and frame.endswith("</svg>")
    assert "North" in frame


def test_run_acceptance_aggregates_failures(tmp_path, monkeypatch):
    from scripts import studio_renderer_acceptance as acc

    monkeypatch.setattr(acc, "inspect_delivered_render", lambda path: {"status": "PASS"})
    good_file = tmp_path / "good.mp4"
    good_file.write_bytes(b"x" * 16)

    def good(out):
        return good_file

    def bad(out):
        raise RuntimeError("renderer exploded")

    monkeypatch.setattr(acc, "BACKENDS", [
        ("native", good, (1080, 1920), 1.0, False),
        ("manim", bad, (1080, 1920), 1.0, False),
    ])
    monkeypatch.setattr(acc, "probe_streams", lambda path: {
        "has_video": True, "has_audio": False,
        "width": 1080, "height": 1920, "duration_seconds": 2.0})

    report = run_acceptance(tmp_path / "out")
    assert report["status"] == "FAIL"
    assert report["backends_total"] == 2
    assert report["backends_passed"] == 1
    by_name = {row["renderer"]: row for row in report["results"]}
    assert by_name["native"]["status"] == "PASS"
    assert by_name["manim"]["status"] == "FAIL"
    assert "renderer exploded" in by_name["manim"]["error"]
    # The report must persist even though one backend failed.
    saved = json.loads((tmp_path / "out" /
                        "renderer_acceptance_report.json").read_text())
    assert saved["status"] == "FAIL"


def test_run_acceptance_flags_media_gate_problems(tmp_path, monkeypatch):
    from scripts import studio_renderer_acceptance as acc

    target = tmp_path / "clip.mp4"
    target.write_bytes(b"x" * 16)
    monkeypatch.setattr(acc, "BACKENDS",
                        [("svg", lambda out: target, (1080, 1920), 1.0, False)])
    monkeypatch.setattr(acc, "probe_streams", lambda path: {
        "has_video": True, "has_audio": True,
        "width": 720, "height": 1280, "duration_seconds": 0.2})
    report = run_acceptance(tmp_path / "out2")
    assert report["status"] == "FAIL"
    problems = report["results"][0]["problems"]
    assert any("unexpected audio" in p for p in problems)
    assert any("size" in p for p in problems)
    assert any("duration" in p for p in problems)


def test_audio_expectation_is_per_backend(tmp_path, monkeypatch):
    # Regression: the character backend muxes narration audio; a silent
    # renderer must not.  Each backend gates its own expectation.
    from scripts import studio_renderer_acceptance as acc

    monkeypatch.setattr(acc, "inspect_delivered_render", lambda path: {"status": "PASS"})
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"x" * 16)
    monkeypatch.setattr(acc, "probe_streams", lambda path: {
        "has_video": True, "has_audio": True,
        "width": 1080, "height": 1920, "duration_seconds": 3.0})

    monkeypatch.setattr(acc, "BACKENDS",
                        [("character", lambda out: target, (1080, 1920), 2.8, True)])
    report = run_acceptance(tmp_path / "out3")
    assert report["status"] == "PASS", report["results"][0]

    monkeypatch.setattr(acc, "BACKENDS",
                        [("native", lambda out: target, (1080, 1920), 1.8, False)])
    report = run_acceptance(tmp_path / "out4")
    assert report["status"] == "FAIL"
    assert any("unexpected audio" in p for p in report["results"][0]["problems"])


def test_real_static_mp4_cannot_certify_motion(tmp_path, monkeypatch):
    import shutil
    import subprocess
    from scripts import studio_renderer_acceptance as acc
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("real FFmpeg fixture required")
    target = tmp_path / "still.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=blue:s=320x180:r=24:d=2", "-c:v", "libx264", str(target)],
                   check=True, timeout=60)
    monkeypatch.setattr(acc, "BACKENDS", [
        ("static_fixture", lambda out: target, (320, 180), 1.8, False)])
    report = acc.run_acceptance(tmp_path / "report")
    assert report["status"] == "FAIL"
    assert report["results"][0]["content_qa"]["is_static"]


def test_local_route_really_animates(tmp_path):
    import shutil
    from scripts import studio_renderer_acceptance as acc
    pytest.importorskip("cairosvg")
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("real FFmpeg fixture required")
    video = acc._map(tmp_path)
    measured = acc.inspect_delivered_render(video)
    assert measured["status"] == "PASS", measured
    assert not measured["is_static"]
