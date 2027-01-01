"""Tests for the production mode registry and planner (mission §5.2)."""
from __future__ import annotations

import pytest

from src.studio_modes import (PRODUCTION_MODES, STAGES, get_mode, resolve_plan,
                              select_mode)
from src.studio_request import migrate_v1_job, validate_request

MISSION_MODE_IDS = (
    "general_educational_short", "daily_news_short", "scientific_short",
    "physics_explainer", "historical_short", "animated_storytelling_short",
    "educational_longform", "scientific_documentary", "historical_documentary",
    "technology_documentary", "research_documentary", "general_documentary",
    "character_storytelling",
)


def request(**overrides):
    payload = {"schema_version": 2, "topic": "Quantum computing basics"}
    payload.update(overrides)
    return validate_request(payload)


def test_registry_has_all_13_mission_modes():
    assert len(PRODUCTION_MODES) == 13
    assert set(PRODUCTION_MODES) == set(MISSION_MODE_IDS)


def test_registry_modes_map_to_controller_engines():
    from src.studio_controller import ALLOWED_MODES
    for mode in PRODUCTION_MODES.values():
        assert mode.engine in ALLOWED_MODES, mode.id
        assert mode.content_type, mode.id
        assert mode.min_duration_seconds > 0
        assert mode.max_duration_seconds >= mode.min_duration_seconds


def test_unknown_mode_raises():
    with pytest.raises(ValueError, match="Unknown production mode"):
        get_mode("coin_operated_projector")
    with pytest.raises(ValueError, match="Unknown production mode"):
        select_mode(request(production_mode="coin_operated_projector"))


def test_explicit_mode_wins_over_auto():
    mode = select_mode(request(production_mode="historical_documentary",
                               topic="anything at all"))
    assert mode.id == "historical_documentary"
    assert mode.engine == "production_v2"


def test_auto_selection_by_content_type():
    assert select_mode(request(content_type="general_short")).id == "general_educational_short"
    assert select_mode(request(content_type="news_short", topic="daily briefing")).id == "daily_news_short"
    assert select_mode(request(content_type="physics_short", target_duration_seconds=45)).id == "scientific_short"
    assert select_mode(request(content_type="physics_short", target_duration_seconds=120)).id == "physics_explainer"


def test_auto_selection_by_topic_and_duration():
    short = request(topic="Quantum physics of light", target_duration_seconds=45)
    assert select_mode(short).id == "physics_explainer"
    doc = request(topic="History of the Mughal empire", target_duration_seconds=600)
    assert select_mode(doc).id == "historical_documentary"
    fallback_short = request(topic="Cooking pasta", target_duration_seconds=30)
    assert select_mode(fallback_short).id == "general_educational_short"
    fallback_doc = request(topic="Cooking pasta", target_duration_seconds=600)
    assert select_mode(fallback_doc).id == "general_documentary"


def test_plan_is_invocable_for_normal_short():
    plan = resolve_plan(request(topic="Photosynthesis", content_type="general_short"))
    assert plan["invocable"] is True
    assert plan["engine"] == "original_shorts"
    assert plan["issues"] == []
    assert plan["publishing_policy"] == "review_only"
    assert plan["stages"] == list(STAGES)


def test_plan_records_duration_violation():
    plan = resolve_plan(request(topic="Photosynthesis", content_type="general_short",
                                target_duration_seconds=900))
    assert plan["invocable"] is False
    assert any("target_duration_seconds" in issue for issue in plan["issues"])


def test_plan_accepts_character_storytelling_with_backend():
    # Phase 3 delivered src/code_video_character.py; both storytelling
    # modes must plan invocable with their own content types.
    for mode_id, duration, content_type in (
            ("animated_storytelling_short", 60, "storytelling_short"),
            ("character_storytelling", 300, "storytelling_long")):
        plan = resolve_plan(request(production_mode=mode_id,
                                    topic="A tale of two cities",
                                    target_duration_seconds=duration))
        assert plan["invocable"] is True, (mode_id, plan["issues"])
        assert plan["content_type"] == content_type
        assert plan["engine"] == "code_video"


def test_plan_refuses_1_1_until_renderer_support_exists():
    plan = resolve_plan(request(content_type="general_short", aspect_ratio="1:1"))
    assert plan["invocable"] is False
    assert any("1:1" in issue and "not supported" in issue for issue in plan["issues"])
    assert plan["supported_aspects"] != ["1:1"]


def test_plan_allows_supported_non_default_aspect_with_note():
    plan = resolve_plan(request(content_type="general_short", aspect_ratio="16:9"))
    assert plan["invocable"] is True, plan["issues"]
    assert plan["aspect_ratio"] == "16:9"
    assert any("differs from" in note for note in plan["notes"])


def test_plan_refuses_missing_topic_from_migration():
    migrated = migrate_v1_job({"version": 1, "mode": "code_video",
                               "content_type": "physics_short", "inputs": {},
                               "options": {}})
    plan = resolve_plan(migrated)
    assert plan["invocable"] is False
    assert any("topic is missing" in issue for issue in plan["issues"])


def test_stage_list_matches_mission_pipeline_order():
    expected = ["intake", "research", "evidence_verification", "editorial_planning",
                "scriptwriting", "storyboarding", "narration", "timing_alignment",
                "visual_planning", "renderer_selection", "scene_generation",
                "scene_verification", "editing", "audio_mixing", "subtitles",
                "quality_assurance", "repair", "packaging", "approval", "publishing"]
    assert list(STAGES) == expected
