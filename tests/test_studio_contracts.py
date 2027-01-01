"""Tests for versioned shared production contracts (mission §5.3)."""
from __future__ import annotations

import json

import pytest

from src.studio_contracts import (CONTRACTS, CONTRACTS_DIR, contract_versions,
                                  migrate_contract, validate_contract)

jsonschema = pytest.importorskip("jsonschema")


def test_registry_covers_mission_contract_list():
    required = {"production_request", "research_dossier", "source", "claim",
                "script", "chapter", "scene", "character", "visual_spec",
                "animation_spec", "narration", "subtitle_timing", "audio_track",
                "timeline", "render_artifact", "quality_report",
                "publishing_package"}
    assert required <= set(CONTRACTS)


def test_all_contract_schema_files_exist_and_parse():
    for name, (filename, version) in CONTRACTS.items():
        path = CONTRACTS_DIR / filename
        assert path.is_file(), f"missing schema for {name}: {path}"
        schema = json.loads(path.read_text(encoding="utf-8"))
        assert schema["type"] == "object", name
        assert schema["properties"]["schema_version"]["const"] == version, name
        jsonschema.Draft202012Validator.check_schema(schema)


def test_versions_reported():
    versions = contract_versions()
    assert versions["production_request"] == 2
    assert all(isinstance(v, int) and v >= 1 for v in versions.values())


def test_valid_production_request_passes():
    data = {"schema_version": 2, "topic": "Solar System", "language": "hindi",
            "target_duration_seconds": 60, "aspect_ratio": "9:16",
            "publishing_policy": "review_only"}
    assert validate_contract("production_request", data) == []


def test_production_request_contract_rejects_bad_documents():
    assert validate_contract("production_request", {"schema_version": 2})
    assert validate_contract("production_request",
                             {"schema_version": 2, "topic": "x", "language": "klingon"})
    assert validate_contract("production_request",
                             {"schema_version": 2, "topic": "x", "surprise": 1})


def test_claim_contract_enforces_status_enum():
    good = {"schema_version": 1, "id": "c1", "text": "Light travels fast",
            "status": "established"}
    assert validate_contract("claim", good) == []
    bad = dict(good, status="totally_true")
    assert validate_contract("claim", bad)


def test_quality_report_contract_enforces_check_shape():
    good = {"schema_version": 1, "status": "PASS",
            "checks": [{"name": "audio", "status": "PASS"}]}
    assert validate_contract("quality_report", good) == []
    bad = {"schema_version": 1, "status": "PASS", "checks": [{"name": "audio"}]}
    assert validate_contract("quality_report", bad)


def test_publishing_package_contract_requires_approval_block():
    bad = {"schema_version": 1, "video_path": "build/x/final.mp4",
           "privacy": "private"}
    assert validate_contract("publishing_package", bad)


def test_source_claim_dossier_documents_validate():
    source = {"schema_version": 1, "id": "s1", "title": "NASA overview",
              "publisher": "NASA", "url": "https://example.invalid",
              "published_at": "2026-01-01"}
    assert validate_contract("source", source) == []
    claim = {"schema_version": 1, "id": "c1", "text": "x", "status": "established",
             "source_ids": ["s1"]}
    assert validate_contract("claim", claim) == []
    dossier = {"schema_version": 1, "topic": "Solar System",
               "content_type": "documentary", "sources": [source], "claims": [claim]}
    assert validate_contract("research_dossier", dossier) == []


def test_migrate_production_request_v1_to_v2():
    v1 = {"version": 1, "mode": "production_v2", "content_type": "documentary",
          "inputs": {"topic": "Semiconductors"}, "options": {}}
    migrated = migrate_contract("production_request", v1, from_version=1)
    assert migrated["schema_version"] == 2
    assert migrated["topic"] == "Semiconductors"
    assert validate_contract("production_request", migrated) == []


def test_migrate_rejects_unknown_paths():
    with pytest.raises(ValueError, match="No migration path"):
        migrate_contract("claim", {}, from_version=0)
    with pytest.raises(ValueError, match="Unknown contract"):
        migrate_contract("banana_stand", {}, from_version=1)
    # Same version is a no-op copy.
    data = {"schema_version": 1, "id": "c", "text": "t", "status": "established"}
    assert migrate_contract("claim", data, from_version=1) == data


def test_unknown_contract_fails_closed():
    with pytest.raises(ValueError, match="Unknown contract"):
        validate_contract("meme", {})
