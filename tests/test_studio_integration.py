"""Phase 2 integration tests for the unified studio controller (mission §5.7).

These tests prove that a structured production request flows through mode
selection, plan verification, engine dispatch, the media gate and the stage
manifest — and that every refusal path fails closed before execution.

The production test renders a real MP4 with real FFmpeg.  Its narration
input is a declared sine tone, the established offline pattern from
``tests/test_studio_controller_real.py``; this is a controller-wiring test,
not narration acceptance.  Neural-TTS acceptance runs live in
``.github/workflows/unified-studio.yml``.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from src import studio_controller as controller
from src.studio_modes import PRODUCTION_MODES, STAGES

REPO_ROOT = Path(__file__).resolve().parents[1]

ENGINES_BY_MODE = {
    "general_educational_short": "original_shorts",
    "daily_news_short": "production_v2",
    "scientific_short": "code_video",
    "physics_explainer": "code_video",
    "historical_short": "code_video",
    "animated_storytelling_short": "code_video",
    "educational_longform": "production_v2",
    "scientific_documentary": "production_v2",
    "historical_documentary": "production_v2",
    "technology_documentary": "production_v2",
    "research_documentary": "docuframe",
    "general_documentary": "production_v2",
    "character_storytelling": "code_video",
}


def _write_request(root: Path, **overrides) -> Path:
    payload = {
        "schema_version": 2,
        "topic": "Wave behavior fundamentals",
        "production_mode": "scientific_short",
        "language": "english",
        "target_duration_seconds": 30,
        "aspect_ratio": "9:16",
        "output_destination": "build/integration",
        "publishing_policy": "review_only",
        "inputs": {},
    }
    payload.update(overrides)
    path = root / "request.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_every_mission_mode_plans_to_its_engine(tmp_path):
    for mode_id, engine in ENGINES_BY_MODE.items():
        mode = PRODUCTION_MODES[mode_id]
        duration = min(max(60.0, mode.min_duration_seconds), mode.max_duration_seconds)
        request = _write_request(tmp_path, production_mode=mode_id,
                                 target_duration_seconds=duration,
                                 aspect_ratio=mode.default_aspect_ratio)
        _root, _req, plan = controller.load_production_request(request)
        assert plan["engine"] == engine, mode_id
        assert plan["production_mode"] == mode_id
        assert plan["stages"] == list(STAGES)
        if mode.invocable:
            assert plan["invocable"] is True, (mode_id, plan["issues"])
        else:
            assert plan["invocable"] is False, mode_id
            assert plan["issues"], mode_id


def test_registry_and_plan_agree_on_non_invocable_modes():
    # Phase 3 added the character storytelling backend; every registered
    # mode must now be invocable and plans must agree with the registry.
    refused = [m.id for m in PRODUCTION_MODES.values() if not m.invocable]
    assert refused == []


def test_non_invocable_request_is_refused_before_execution(tmp_path):
    # The refusal path itself must stay intact for plans with real gaps
    # (here: the explicit 1:1 renderer gap) and must leave no state behind.
    request = _write_request(tmp_path, production_mode="scientific_short",
                             topic="Wave optics", aspect_ratio="1:1")
    with pytest.raises(ValueError, match="not invocable"):
        controller.run_request(request)
    # Nothing executed: no checkpoint state, no derived job.
    assert not (tmp_path / "studio_state.json").exists()
    assert not (tmp_path / "studio_job.json").exists()


def test_1_1_request_is_refused_with_explicit_renderer_gap(tmp_path):
    request = _write_request(tmp_path, production_mode="scientific_short",
                             aspect_ratio="1:1")
    _root, _req, plan = controller.load_production_request(request)
    assert plan["invocable"] is False
    assert any("1:1" in issue and "not supported" in issue for issue in plan["issues"])


def test_missing_topic_from_v1_migration_is_refused(tmp_path):
    (tmp_path / "job.json").write_text(json.dumps(
        {"version": 1, "mode": "code_video", "content_type": "physics_short",
         "inputs": {"audio": "a.wav", "scenes": "s.json"}, "options": {}}),
        encoding="utf-8")
    _root, request, plan = controller.load_production_request(tmp_path / "job.json")
    assert request.topic == ""
    assert plan["invocable"] is False
    assert any("topic is missing" in issue for issue in plan["issues"])


def test_v1_job_spec_check_still_works(tmp_path):
    (tmp_path / "a.wav").write_bytes(b"x")
    (tmp_path / "s.json").write_text("[]", encoding="utf-8")
    spec = tmp_path / "job.json"
    spec.write_text(json.dumps(
        {"version": 1, "mode": "code_video", "content_type": "physics_short",
         "inputs": {"audio": "a.wav", "scenes": "s.json"}, "options": {}}),
        encoding="utf-8")
    controller.main(["check", str(spec)])


def test_diagnostics_exposes_modes_renderers_and_contracts():
    report = controller.diagnostics()
    assert len(report["production_modes"]) == 13
    assert set(report["controller_engines"]) == {"code_video", "docuframe",
                                                 "production_v2", "original_shorts"}
    assert report["contract_versions"]["production_request"] == 2
    assert {r["renderer"] for r in report["renderers"]} >= {
        "native", "manim", "blender", "svg", "docuframe", "character"}
    assert any(c["name"] == "ffmpeg" for c in report["checks"])


def test_cli_plan_and_validate_agree(tmp_path):
    request = _write_request(tmp_path)
    for command in ("validate", "plan"):
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "studio.py"),
             command, str(request)],
            capture_output=True, text=True, timeout=120, cwd=REPO_ROOT)
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        if command == "validate":
            assert payload == {"valid": True, "violations": []}
        else:
            assert payload["engine"] == "code_video"
            assert payload["invocable"] is True


def _ffmpeg_available() -> bool:
    import shutil
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


@pytest.mark.skipif(not _ffmpeg_available(), reason="FFmpeg/FFprobe unavailable")
@pytest.mark.skipif(__import__("importlib").util.find_spec("PIL") is None,
                    reason="Pillow unavailable")
def test_real_production_run_through_unified_controller(tmp_path):
    import shutil
    import subprocess as sp
    from core.ffmpeg_utils import probe_streams

    # Narration input: declared diagnostic tone (offline wiring test; neural
    # narration acceptance runs in .github/workflows/unified-studio.yml).
    sp.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
            "-i", "sine=frequency=440:duration=30", "-ac", "1",
            str(tmp_path / "voice.wav")], check=True, timeout=60)
    scenes = [
        {"kind": "wave", "title": "Travelling wave", "labels": ["illustrative"],
         "values": [1], "seconds": 10},
        {"kind": "bars", "title": "Amplitude comparison", "labels": ["sample"],
         "values": [3], "seconds": 10},
        {"kind": "timeline", "title": "Signal timeline",
         "labels": ["t=0", "t=5", "t=10"],
         "values": [0, 5, 10], "seconds": 10},
    ]
    (tmp_path / "scenes.json").write_text(json.dumps(scenes), encoding="utf-8")
    (tmp_path / "transcript.txt").write_text(
        "Wave behavior fundamentals demonstrated with a travelling wave, "
        "an amplitude comparison and a signal timeline.", encoding="utf-8")
    request = _write_request(
        tmp_path, production_mode="scientific_short",
        content_type="physics_short", topic="Wave behavior fundamentals",
        inputs={"audio": "voice.wav", "scenes": "scenes.json",
                "transcript": "transcript.txt"})

    report = controller.run_request(request)
    assert report["editorial"] == "REVIEW_REQUIRED"
    assert report["release_eligible"] is False
    assert report["technical"] == "PASS"

    video = tmp_path / "final.mp4"
    assert video.is_file()
    info = probe_streams(video)
    assert info["has_video"] and info["has_audio"]
    assert info["video_codec"] == "h264"
    assert (info["width"], info["height"]) == (1080, 1920)
    assert 25 <= info["duration_seconds"] <= 60
    assert (tmp_path / "captions.srt").is_file()

    manifest = json.loads((tmp_path / "studio_stages.json").read_text(encoding="utf-8"))
    assert manifest["upload"] == "DISABLED"
    assert manifest["engine"] == "code_video"
    assert set(manifest["stages"]) == set(STAGES)
    assert manifest["stages"]["scene_generation"]["status"] == "done"
    assert manifest["stages"]["subtitles"]["status"] == "done"
    assert manifest["stages"]["approval"]["status"] == "review_required"
    assert manifest["stages"]["publishing"]["status"] == "disabled"
    # Stages that declare artifacts must actually point at real files.
    for name in ("intake", "scene_generation", "subtitles", "quality_assurance"):
        artifacts = manifest["stages"][name]["artifacts"]
        assert artifacts, name
        for artifact in artifacts:
            assert Path(artifact).exists(), (name, artifact)

    state = json.loads((tmp_path / "studio_state.json").read_text(encoding="utf-8"))
    assert state["result"]["path"].endswith("final.mp4")


def test_package_and_approval_verification_fail_closed(tmp_path):
    # A build directory without a video cannot be packaged.
    with pytest.raises(ValueError, match="final.mp4"):
        controller.build_package(tmp_path)
    # With a video, packaging succeeds but approval verification refuses
    # until the established human review contract approves the package.
    (tmp_path / "final.mp4").write_bytes(b"not really an mp4")
    package = controller.build_package(tmp_path)
    assert package["privacy"] == "private"
    assert package["approval"]["status"] == "REVIEW_REQUIRED"
    package_path = tmp_path / "publishing_package.json"
    package_path.write_text(json.dumps(package), encoding="utf-8")
    with pytest.raises(ValueError):
        controller.verify_approval(package_path)
