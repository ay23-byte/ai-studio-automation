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


def test_probe_reports_missing_renderer_dependency_honestly():
    # The Blender backend imports the bpy module (it never shells out to a
    # blender binary); the probe must check what the implementation uses.
    spec = get_renderer("blender")
    result = probe_renderer(spec)
    bpy_checks = [c for c in result["checks"] if c["name"] == "python:bpy"]
    assert len(bpy_checks) == 1
    # Either bpy is genuinely importable or the renderer is unavailable.
    if bpy_checks[0]["status"] != "PASS":
        assert result["available"] is False
    # The binary list must not claim a blender executable the code never runs.
    assert not [c for c in result["checks"] if c["name"] == "binary:blender"]


def test_svg_and_map_probes_declare_cairosvg_dependency():
    for renderer_id in ("svg", "map"):
        result = probe_renderer(get_renderer(renderer_id))
        module_checks = [c for c in result["checks"]
                         if c["name"] == "python:cairosvg"]
        assert len(module_checks) == 1, renderer_id
        if module_checks[0]["status"] != "PASS":
            assert result["available"] is False, renderer_id


def test_scene_kind_routing():
    assert select_renderer("wave") == "manim"
    assert select_renderer("orbit") == "blender"
    assert select_renderer("bars") == "svg"
    assert select_renderer("timeline") == "svg"
    assert select_renderer("line") == "svg"
    assert select_renderer("chart") == "svg"
    assert select_renderer("text") == "svg"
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
