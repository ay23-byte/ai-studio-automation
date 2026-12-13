"""Tests for the renderer abstraction (mission §5.5)."""
from __future__ import annotations

from src.studio_renderers import (RENDERERS, get_renderer, probe_renderers,
                                  probe_renderer, renderer_capabilities,
                                  select_renderer)


def test_registry_covers_mission_renderer_list():
    expected = {"native", "manim", "blender", "svg", "html", "docuframe",
                "archival", "generated", "map", "character"}
    assert set(RENDERERS) == expected


def test_every_renderer_exposes_capabilities_and_dependencies():
    for spec in RENDERERS.values():
        assert spec.display_name
        assert spec.scene_kinds, spec.id
        assert spec.supported_formats, spec.id
        assert spec.supported_aspects, spec.id
        assert spec.min_disk_mb > 0


def test_probe_results_match_environment_without_executing():
    results = probe_renderers()
    assert len(results) == len(RENDERERS)
    for result in results:
        assert set(result) >= {"renderer", "available", "checks",
                               "supported_aspects", "supported_formats"}
        # Availability must equal all dependency checks passing.
        assert result["available"] == all(
            c["status"] == "PASS" for c in result["checks"])
        for check in result["checks"]:
            assert check["name"] and check["status"] in ("PASS", "FAIL")


def test_probe_reports_missing_binary_honestly():
    spec = get_renderer("blender")
    result = probe_renderer(spec)
    blender_checks = [c for c in result["checks"] if c["name"] == "binary:blender"]
    assert len(blender_checks) == 1
    # Either blender is genuinely on PATH or the renderer is reported unavailable.
    if not blender_checks[0]["status"] == "PASS":
        assert result["available"] is False


def test_scene_kind_routing():
    assert select_renderer("wave") == "manim"
    assert select_renderer("orbit") == "blender"
    assert select_renderer("bars") == "svg"
    assert select_renderer("timeline") == "svg"
    assert select_renderer("chart") == "svg"
    assert select_renderer("diagram") == "svg"
    assert select_renderer("map") == "map"
    assert select_renderer("character") == "character"
    assert select_renderer("generic") == "native"
    assert select_renderer("unmapped_kind") == "native"


def test_capabilities_declare_1_1_gap_explicitly():
    caps = renderer_capabilities()
    # No renderer supports 1:1 yet; the gap must be visible, not silent.
    assert caps["square_1_1_supported"] is False
    for spec in caps["renderers"]:
        assert "1:1" not in spec["supported_aspects"]


def test_get_renderer_rejects_unknown_id():
    try:
        get_renderer("hologram")
    except ValueError as exc:
        assert "hologram" in str(exc)
    else:
        raise AssertionError("unknown renderer must fail closed")
