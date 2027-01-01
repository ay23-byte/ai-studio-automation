"""Tests for the schema-v2 production request (mission §5.1)."""
from __future__ import annotations

import pytest

from src.studio_request import (ASPECT_RATIOS, LANGUAGES, PUBLISHING_POLICIES,
                                ProductionRequest, migrate_v1_job,
                                validate_request)


def minimal(**overrides):
    payload = {"schema_version": 2, "topic": "Solar System"}
    payload.update(overrides)
    return payload


def test_minimal_request_gets_defaults():
    request = validate_request(minimal())
    assert request.topic == "Solar System"
    assert request.language == "english"
    assert request.aspect_ratio == "9:16"
    assert request.publishing_policy == "review_only"
    assert request.audience == "general"
    assert request.target_duration_seconds == 60.0
    assert request.research["min_sources"] >= 1
    assert request.quality["require_captions"] is True


def test_full_request_round_trips():
    payload = minimal(
        production_mode="scientific_documentary",
        content_type="scientific_documentary",
        language="hindi",
        target_duration_seconds=900,
        audience="university students",
        visual_style="documentary",
        aspect_ratio="16:9",
        narration={"voice_gender": "female", "provider": "chatterbox"},
        research={"min_sources": 8, "require_primary": True,
                  "allow_discovery": False},
        quality={"require_captions": True, "min_quality": "PASS"},
        output_destination="build/studio_demo",
        resource_budget={"max_wall_clock_seconds": 3600, "max_disk_mb": 4096},
        publishing_policy="private_after_review",
    )
    request = validate_request(payload)
    data = request.to_dict()
    for key, value in payload.items():
        assert data[key] == value, key
    # Round trip stays valid.
    assert validate_request(data).to_dict() == data


def test_topic_required_and_bounded():
    with pytest.raises(ValueError, match="schema_version"):
        validate_request({"schema_version": 3, "topic": "x"})
    with pytest.raises(ValueError, match="topic"):
        validate_request({"schema_version": 2, "topic": "  "})
    with pytest.raises(ValueError, match="topic"):
        validate_request(minimal(topic="x" * 501))


def test_unknown_field_rejected():
    with pytest.raises(ValueError, match="Unknown"):
        validate_request(minimal(nonsense=True))


def test_enum_validation():
    with pytest.raises(ValueError, match="language"):
        validate_request(minimal(language="klingon"))
    with pytest.raises(ValueError, match="aspect ratio"):
        validate_request(minimal(aspect_ratio="4:3"))
    with pytest.raises(ValueError, match="publishing_policy"):
        validate_request(minimal(publishing_policy="public_now"))
    assert "hinglish" in LANGUAGES and "1:1" in ASPECT_RATIOS
    assert "review_only" in PUBLISHING_POLICIES


def test_duration_bounds():
    with pytest.raises(ValueError, match="target_duration_seconds"):
        validate_request(minimal(target_duration_seconds=4))
    with pytest.raises(ValueError, match="target_duration_seconds"):
        validate_request(minimal(target_duration_seconds=1801))
    validate_request(minimal(target_duration_seconds=1800))


def test_resource_budget_bounds():
    with pytest.raises(ValueError, match="max_wall_clock_seconds"):
        validate_request(minimal(resource_budget={"max_wall_clock_seconds": 0}))
    with pytest.raises(ValueError, match="max_disk_mb"):
        validate_request(minimal(resource_budget={"max_disk_mb": -1}))


def test_output_destination_must_stay_inside_workspace():
    with pytest.raises(ValueError, match="inside the workspace"):
        validate_request(minimal(output_destination="/etc/passwd"))
    with pytest.raises(ValueError, match="inside the workspace"):
        validate_request(minimal(output_destination="../escape"))
    validate_request(minimal(output_destination="build/studio"))


def test_migrate_v1_job_preserves_engine_inputs_without_inventing_topic():
    v1 = {"version": 1, "mode": "code_video", "content_type": "physics_short",
          "inputs": {"topic": "Relativity"}, "options": {"language": "hinglish"}}
    request = migrate_v1_job(v1)
    assert isinstance(request, ProductionRequest)
    assert request.topic == "Relativity"
    assert request.language == "hinglish"
    assert request.content_type == "physics_short"
    assert request.inputs == {"topic": "Relativity"}
    assert request.migrated_from == "v1"

    # Migration must never fabricate a topic: an absent topic stays empty
    # and only fails when the migrated request is validated.
    topicless = migrate_v1_job({"version": 1, "mode": "code_video",
                                "content_type": "physics_short",
                                "inputs": {}, "options": {}})
    assert topicless.topic == ""
    with pytest.raises(ValueError, match="topic"):
        validate_request(topicless.to_dict())


def test_migrated_documentary_maps_to_longform_defaults():
    request = migrate_v1_job({"version": 1, "mode": "production_v2",
                              "content_type": "documentary",
                              "inputs": {"topic": "Semiconductors"},
                              "options": {}})
    assert request.aspect_ratio == "16:9"
    assert request.target_duration_seconds == 600.0
    assert validate_request(request.to_dict()).topic == "Semiconductors"


def test_rejects_non_v1_migration_source():
    with pytest.raises(ValueError, match="v1"):
        migrate_v1_job({"version": 2, "topic": "x"})
