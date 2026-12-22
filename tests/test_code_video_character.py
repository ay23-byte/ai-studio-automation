"""Tests for the character storytelling backend (mission §6.7)."""
from __future__ import annotations

import json
import math
import struct
import wave

import pytest

from src.code_video_character import (MAX_STORY_BYTES, render_story,
                                      validate_story)


def _story():
    return {
        "title": "The Lighthouse Keeper",
        "language": "english",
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
            {"id": "tower", "style": "night",
             "palette": {"sky": "#0b1a33", "ground": "#2b2f36"},
             "origin": "original"},
        ],
        "scenes": [
            {"id": "s1", "environment_id": "shore",
             "character_ids": ["mira", "beacon"],
             "action": "Mira arrives at the shore", "duration": 3,
             "camera": {"zoom": 1.0}, "beat": "setup",
             "dialogue": {"speaker_id": "mira",
                          "text": "What a night for a lantern."}},
            {"id": "s2", "environment_id": "tower",
             "character_ids": ["mira", "beacon"],
             "action": "They climb the tower", "duration": 3,
             "beat": "development"},
            {"id": "s3", "environment_id": "shore",
             "character_ids": ["beacon"],
             "action": "The beam sweeps the sea", "duration": 4,
             "beat": "resolution",
             "dialogue": {"speaker_id": "beacon", "text": "Steady now."}},
        ],
        "acts": [{"name": "Arrival", "scene_ids": ["s1"]},
                 {"name": "Climb", "scene_ids": ["s2"]},
                 {"name": "Light", "scene_ids": ["s3"]}],
    }


def _write_wav(path, seconds=4.0, rate=24000, hz=220.0):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for i in range(int(seconds * rate)):
            value = int(11000 * math.sin(2 * math.pi * hz * i / rate))
            frames += struct.pack("<h", value)
        handle.writeframes(bytes(frames))
    return path


def test_valid_story_passes():
    story = validate_story(_story())
    assert story["title"] == "The Lighthouse Keeper"


def test_duplicate_character_id_rejected():
    story = _story()
    story["characters"][1]["id"] = "mira"
    with pytest.raises(ValueError, match="duplicate character"):
        validate_story(story)


def test_undeclared_environment_reference_rejected():
    story = _story()
    story["scenes"][0]["environment_id"] = "castle"
    with pytest.raises(ValueError, match="not declared"):
        validate_story(story)


def test_undeclared_character_reference_rejected():
    story = _story()
    story["scenes"][0]["character_ids"] = ["mira", "ghost"]
    with pytest.raises(ValueError, match="undeclared character"):
        validate_story(story)


def test_http_origin_rejected_for_licensing():
    story = _story()
    story["characters"][0]["origin"] = "http://example.org/sprite.png"
    with pytest.raises(ValueError, match="https attribution"):
        validate_story(story)
    story["characters"][0]["origin"] = "https://example.org/sprite.png"
    validate_story(story)


def test_children_age_band_lexical_screen():
    story = _story()
    story["age_band"] = "children"
    story["scenes"][1]["action"] = "the knight draws blood"
    with pytest.raises(ValueError, match="lexical screen"):
        validate_story(story)


def test_dialogue_speaker_must_be_in_scene():
    story = _story()
    story["scenes"][2]["dialogue"]["speaker_id"] = "mira"
    with pytest.raises(ValueError, match="speaker must appear"):
        validate_story(story)


def test_acts_must_partition_scenes_in_order():
    story = _story()
    story["acts"] = [{"name": "Only", "scene_ids": ["s1"]}]
    with pytest.raises(ValueError, match="partition scenes"):
        validate_story(story)


def test_unknown_fields_rejected():
    story = _story()
    story["surprise"] = 1
    with pytest.raises(ValueError, match="unknown fields"):
        validate_story(story)


def test_camera_bounds_enforced():
    story = _story()
    story["scenes"][0]["camera"]["zoom"] = 9
    with pytest.raises(ValueError, match="camera.zoom"):
        validate_story(story)


def test_character_origin_and_appearance_shape_enforced():
    story = _story()
    story["characters"][0]["appearance"]["shape"] = "spiky"
    with pytest.raises(ValueError, match="shape"):
        validate_story(story)


def test_render_story_produces_gated_media(tmp_path):
    from core.ffmpeg_utils import probe_streams, tools_available
    if not all(tools_available().values()):
        pytest.skip("FFmpeg/FFprobe unavailable")
    audio = _write_wav(tmp_path / "narration.wav", seconds=4.0)
    target = render_story(_story(), audio, tmp_path / "story.mp4", vertical=True)
    info = probe_streams(target)
    assert info["has_video"] and info["has_audio"]
    assert (info["width"], info["height"]) == (1080, 1920)
    assert info["video_codec"] == "h264"
    assert abs(info["duration_seconds"] - 4.0) <= 0.35
    assert target.stat().st_size > 10000


def test_render_story_landscape_dimensions(tmp_path):
    from core.ffmpeg_utils import probe_streams, tools_available
    if not all(tools_available().values()):
        pytest.skip("FFmpeg/FFprobe unavailable")
    audio = _write_wav(tmp_path / "narration.wav", seconds=3.0, hz=330.0)
    target = render_story(_story(), audio, tmp_path / "story.mp4", vertical=False)
    info = probe_streams(target)
    assert (info["width"], info["height"]) == (1920, 1080)
    assert abs(info["duration_seconds"] - 3.0) <= 0.35


def test_fonts_resolve_bundled_devanagari_without_system_fonts():
    """Regression (CI-001): bare-name lookup fails on hosts without system
    fonts; bundled assets/fonts must cover Devanagari."""
    from core.fonts import font_path
    from src.code_video_character import _fonts_for
    story = _story()
    story["language"] = "hindi"
    story["title"] = "प्रकाश का रास्ता"
    story["scenes"][0]["dialogue"]["text"] = "आज रात बहुत अंधेरा है।"
    fonts = _fonts_for(story)
    assert fonts["dialogue"].getname()[0] != ""  # a real loaded face
    assert font_path("प्रकाश") != ""


def test_render_rejects_missing_audio(tmp_path):
    with pytest.raises(ValueError, match="audio"):
        render_story(_story(), tmp_path / "absent.wav", tmp_path / "out.mp4")


def test_devanagari_story_renders_when_font_available(tmp_path):
    from core.ffmpeg_utils import probe_streams, tools_available
    if not all(tools_available().values()):
        pytest.skip("FFmpeg/FFprobe unavailable")
    try:
        from PIL import ImageFont
        ImageFont.truetype("NotoSansDevanagari-Regular.ttf", 24)
    except OSError:
        # The renderer must resolve the repo-bundled Devanagari face; only a
        # host with neither system nor bundled fonts may skip.
        from core.fonts import font_path
        if not font_path("प्रकाश"):
            pytest.skip("No Devanagari font installed (system or bundled)")
    story = _story()
    story["language"] = "hindi"
    story["title"] = "प्रकाश का रास्ता"
    story["scenes"][0]["dialogue"]["text"] = "आज रात बहुत अंधेरा है।"
    audio = _write_wav(tmp_path / "narration.wav", seconds=3.0)
    target = render_story(story, audio, tmp_path / "hi.mp4", vertical=True)
    info = probe_streams(target)
    assert info["has_video"] and info["has_audio"]


def test_load_job_accepts_storytelling_inputs(tmp_path):
    import importlib
    controller = importlib.import_module("src.studio_controller")
    (tmp_path / "audio.wav").write_bytes(b"x")
    (tmp_path / "story.json").write_text(json.dumps(_story()), encoding="utf-8")
    spec = tmp_path / "job.json"
    spec.write_text(json.dumps(
        {"version": 1, "mode": "code_video", "content_type": "storytelling_short",
         "inputs": {"audio": "audio.wav", "story": "story.json"},
         "options": {}}), encoding="utf-8")
    _root, job, mode, digest = controller.load_job(spec)
    assert mode == "code_video" and job["content_type"] == "storytelling_short"
    assert len(digest) == 64


def test_load_job_rejects_storytelling_renderer_flags(tmp_path):
    import importlib
    controller = importlib.import_module("src.studio_controller")
    (tmp_path / "audio.wav").write_bytes(b"x")
    (tmp_path / "story.json").write_text(json.dumps(_story()), encoding="utf-8")
    spec = tmp_path / "job.json"
    spec.write_text(json.dumps(
        {"version": 1, "mode": "code_video", "content_type": "storytelling_short",
         "inputs": {"audio": "audio.wav", "story": "story.json"},
         "options": {"svg": True}}), encoding="utf-8")
    with pytest.raises(ValueError, match="no renderer flags"):
        controller.load_job(spec)


def test_load_job_accepts_historical_short_content_type(tmp_path):
    # Regression: the historical_short mode is registered invocable, so the
    # controller whitelist must accept its content type.
    import importlib
    controller = importlib.import_module("src.studio_controller")
    (tmp_path / "audio.wav").write_bytes(b"x")
    (tmp_path / "scenes.json").write_text("[]", encoding="utf-8")
    spec = tmp_path / "job.json"
    spec.write_text(json.dumps(
        {"version": 1, "mode": "code_video", "content_type": "historical_short",
         "inputs": {"audio": "audio.wav", "scenes": "scenes.json"},
         "options": {}}), encoding="utf-8")
    _root, _job, mode, _digest = controller.load_job(spec)
    assert mode == "code_video"


def test_oversized_story_rejected(tmp_path):
    import importlib
    controller = importlib.import_module("src.studio_controller")
    (tmp_path / "audio.wav").write_bytes(b"x")
    (tmp_path / "story.json").write_text(
        json.dumps(_story()) + " " * MAX_STORY_BYTES, encoding="utf-8")
    spec = tmp_path / "job.json"
    spec.write_text(json.dumps(
        {"version": 1, "mode": "code_video", "content_type": "storytelling_short",
         "inputs": {"audio": "audio.wav", "story": "story.json"},
         "options": {}}), encoding="utf-8")
    with pytest.raises(ValueError, match="exceeds limit"):
        controller.load_job(spec)


def test_controller_runs_storytelling_request_end_to_end(tmp_path):
    """Full v2 request -> plan -> job -> render -> media gate -> manifest."""
    from core.ffmpeg_utils import probe_streams, tools_available
    if not all(tools_available().values()):
        pytest.skip("FFmpeg/FFprobe unavailable")
    import importlib
    controller = importlib.import_module("src.studio_controller")
    _write_wav(tmp_path / "narration.wav", seconds=4.0)
    (tmp_path / "story.json").write_text(json.dumps(_story()), encoding="utf-8")
    request = {
        "schema_version": 2,
        "topic": "The Lighthouse Keeper",
        "production_mode": "animated_storytelling_short",
        "content_type": "storytelling_short",
        "language": "english",
        "target_duration_seconds": 30,
        "aspect_ratio": "9:16",
        "output_destination": "out",
        "publishing_policy": "review_only",
        "inputs": {"audio": "narration.wav", "story": "story.json"},
    }
    spec = tmp_path / "request.json"
    spec.write_text(json.dumps(request), encoding="utf-8")
    result = controller.run_request(spec)
    video = tmp_path / "final.mp4"
    assert video.is_file()
    info = probe_streams(video)
    assert info["has_video"] and info["has_audio"]
    assert (info["width"], info["height"]) == (1080, 1920)
    assert result["editorial"] == "REVIEW_REQUIRED"
    assert result["release_eligible"] is False
    stages = json.loads((tmp_path / "studio_stages.json").read_text(encoding="utf-8"))
    assert stages["upload"] == "DISABLED"
    assert stages["stages"]["scene_generation"]["status"] == "done"
    assert stages["stages"]["publishing"]["status"] == "disabled"
    assert (tmp_path / "studio_state.json").is_file()
