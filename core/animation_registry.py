"""Validated 36-capability Animation Registry & Declarative Scene-Spec Contract.

Implements Master Engineering Mission §12 (declarative, bounded, non-executable
scene specification validation) and §13 (the 36 mandatory animation capabilities
mapped honestly to their actual renderer modules and verification/blocker state).

No capability is marked VERIFIED without real rendered acceptance evidence.
"""
from __future__ import annotations

import math
from typing import Any

# Keys that must never appear in a declarative scene spec (prevents arbitrary
# code execution from model-generated specs — Master Prompt §4 & §12).
FORBIDDEN_SPEC_KEYS = frozenset({
    "code", "python_code", "js_code", "javascript", "shell", "command", "cmd",
    "eval", "exec", "subprocess", "import", "__import__", "script_body",
})

# Bounded resource limits for deterministic rendering.
MAX_WIDTH = 3840
MAX_HEIGHT = 2160
MAX_FPS = 60
MAX_DURATION_SECONDS = 300.0
MAX_ELEMENTS = 128
MAX_KEYFRAMES_PER_ELEMENT = 64

ALLOWED_EASINGS = frozenset({
    "linear", "ease_in", "ease_out", "ease_in_out",
    "cubic_in_out", "expo_out", "spring", "step",
})

# Exact 36 capabilities from Master Engineering Mission §13.
# Status semantics:
#   - INTEGRATED: wired into the production router/renderer and callable.
#   - IMPLEMENTED: code exists in repo but not yet verified end-to-end across all pipelines.
#   - PARTIAL: partial primitive exists; full capability or renderer deps incomplete.
#   - BLOCKED: requires external runtime/tooling not available in CI/cloud sandbox.
ANIMATION_CAPABILITIES: tuple[dict[str, Any], ...] = (
    # Geographical animations (1-6)
    {"id": "ANIM-01", "group": "geographical", "name": "Country outline reveals",
     "renderer": "core/map_scene.py", "entry": "render_map_scene",
     "required_keys": ("visual_type", "map_spec"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-02", "group": "geographical", "name": "Regional highlights",
     "renderer": "core/map_scene.py", "entry": "render_map_scene",
     "required_keys": ("visual_type", "map_spec"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-03", "group": "geographical", "name": "Animated borders",
     "renderer": "src/code_video_map.py", "entry": "build_map_spec",
     "required_keys": ("places",), "deterministic": True,
     "status": "PARTIAL", "blocker": "D3/GeoJSON live border animation requires Remotion/Chromium runtime"},
    {"id": "ANIM-04", "group": "geographical", "name": "Trade routes",
     "renderer": "core/map_scene.py", "entry": "render_map_scene",
     "required_keys": ("visual_type", "map_spec"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-05", "group": "geographical", "name": "Geographical camera zooms",
     "renderer": "core/map_scene.py", "entry": "render_map_scene",
     "required_keys": ("visual_type", "map_spec"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-06", "group": "geographical", "name": "Historical map transformations",
     "renderer": "src/code_video_map.py", "entry": "build_map_spec",
     "required_keys": ("places",), "deterministic": True,
     "status": "PARTIAL", "blocker": "Licensed historical border GeoJSON datasets + Remotion render pending"},

    # Data visualization (7-12)
    {"id": "ANIM-07", "group": "data_visualization", "name": "Animated bar charts",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("chart_spec", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-08", "group": "data_visualization", "name": "Animated line charts",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("chart_spec", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-09", "group": "data_visualization", "name": "Pie and donut charts",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("chart_spec", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-10", "group": "data_visualization", "name": "Numerical counters",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("kpi_spec", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-11", "group": "data_visualization", "name": "Comparative statistics",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("comparison_spec", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-12", "group": "data_visualization", "name": "Economic growth visualization",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("chart_spec", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},

    # Historical storytelling (13-18)
    {"id": "ANIM-13", "group": "historical", "name": "Animated timelines",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("timeline_events", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-14", "group": "historical", "name": "Historical event markers",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("timeline_events", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-15", "group": "historical", "name": "Archival photograph parallax",
     "renderer": "core/parallax.py", "entry": "render_parallax",
     "required_keys": ("image_path",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-16", "group": "historical", "name": "Document reveals",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("on_screen_text", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-17", "group": "historical", "name": "Historical date transitions",
     "renderer": "src/code_video_remotion.py", "entry": "render_remotion_scene",
     "required_keys": ("date_label",), "deterministic": True,
     "status": "PARTIAL", "blocker": "Remotion node_modules/Chromium not installed in sandbox"},
    {"id": "ANIM-18", "group": "historical", "name": "Era-to-era visual transformations",
     "renderer": "core/visual_style_bible.py", "entry": "resolve_style_bible",
     "required_keys": ("topic",), "deterministic": True,
     "status": "PARTIAL", "blocker": "Cross-era style morphing requires Remotion/Blender acceptance render"},

    # Scientific and engineering animation (19-26)
    {"id": "ANIM-19", "group": "scientific", "name": "Equation transformations",
     "renderer": "src/code_video_manim.py", "entry": "render_manim",
     "required_keys": ("expression",), "deterministic": True,
     "status": "BLOCKED", "blocker": "manim + libcairo2/libpango not installed in sandbox"},
    {"id": "ANIM-20", "group": "scientific", "name": "Wave propagation",
     "renderer": "core/code_video_v3.py", "entry": "render_code_video_v3",
     "required_keys": ("kind",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-21", "group": "scientific", "name": "Particle visualization",
     "renderer": "core/code_video_v3.py", "entry": "render_code_video_v3",
     "required_keys": ("kind",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-22", "group": "scientific", "name": "Technical diagrams",
     "renderer": "src/code_video_svg.py", "entry": "render_svg",
     "required_keys": ("kind",), "deterministic": True,
     "status": "PARTIAL", "blocker": "libcairo2 unavailable in sandbox for SVG rasterization"},
    {"id": "ANIM-23", "group": "scientific", "name": "Mechanical system explanations",
     "renderer": "src/code_video_blender.py", "entry": "render_blender",
     "required_keys": ("scene_kind",), "deterministic": True,
     "status": "BLOCKED", "blocker": "blender binary not installed in sandbox"},
    {"id": "ANIM-24", "group": "scientific", "name": "Scientific simulations",
     "renderer": "src/code_video_scientific.py", "entry": "plan_scientific_animation",
     "required_keys": ("topic",), "deterministic": True,
     "status": "PARTIAL", "blocker": "Full simulation renders require Manim/Blender provisioning"},
    {"id": "ANIM-25", "group": "scientific", "name": "Molecular and crystal structure visualization",
     "renderer": "src/code_video_blender.py", "entry": "render_blender",
     "required_keys": ("scene_kind",), "deterministic": True,
     "status": "BLOCKED", "blocker": "blender binary not installed in sandbox"},
    {"id": "ANIM-26", "group": "scientific", "name": "Exploded-view engineering animation",
     "renderer": "src/code_video_blender.py", "entry": "render_blender",
     "required_keys": ("scene_kind",), "deterministic": True,
     "status": "BLOCKED", "blocker": "blender binary not installed in sandbox"},

    # Cinematic and editorial animation (27-36)
    {"id": "ANIM-27", "group": "editorial", "name": "Kinetic typography",
     "renderer": "src/code_video_remotion.py", "entry": "render_remotion_scene",
     "required_keys": ("headline",), "deterministic": True,
     "status": "PARTIAL", "blocker": "Remotion node_modules/Chromium not installed in sandbox"},
    {"id": "ANIM-28", "group": "editorial", "name": "Professional lower thirds",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("lower_third_spec",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-29", "group": "editorial", "name": "Animated callouts",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("on_screen_text", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-30", "group": "editorial", "name": "Split-screen comparisons",
     "renderer": "core/graphic_scenes.py", "entry": "render_graphic_scene",
     "required_keys": ("comparison_spec", "source_label"), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-31", "group": "editorial", "name": "Chapter transitions",
     "renderer": "core/graphic_scenes.py", "entry": "render_chapter_title",
     "required_keys": ("title",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-32", "group": "editorial", "name": "2.5D depth parallax",
     "renderer": "core/parallax.py", "entry": "render_parallax",
     "required_keys": ("image_path",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-33", "group": "editorial", "name": "Cinematic 3D camera movements",
     "renderer": "src/code_video_blender.py", "entry": "render_blender",
     "required_keys": ("scene_kind",), "deterministic": True,
     "status": "BLOCKED", "blocker": "blender binary not installed in sandbox"},
    {"id": "ANIM-34", "group": "editorial", "name": "Object reveals",
     "renderer": "core/cinematic_motion.py", "entry": "build_motion_filter",
     "required_keys": ("motion",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-35", "group": "editorial", "name": "Procedural backgrounds",
     "renderer": "core/visual_style_bible.py", "entry": "render_background",
     "required_keys": ("theme_id",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
    {"id": "ANIM-36", "group": "editorial", "name": "Professional motion transitions",
     "renderer": "src/code_video_crossfade.py", "entry": "build_crossfade_filter",
     "required_keys": ("duration_seconds",), "deterministic": True,
     "status": "INTEGRATED", "blocker": None},
)

CAPABILITIES_BY_ID: dict[str, dict[str, Any]] = {row["id"]: row for row in ANIMATION_CAPABILITIES}


def _scan_forbidden_keys(obj: Any, path: str = "$") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).strip().lower()
            if kl in FORBIDDEN_SPEC_KEYS:
                hits.append(f"forbidden executable key '{k}' at {path}")
            hits.extend(_scan_forbidden_keys(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            hits.extend(_scan_forbidden_keys(item, f"{path}[{i}]"))
    return hits


def validate_animation_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Validate a declarative animation scene specification against §12 bounds."""
    errors: list[str] = []
    if not isinstance(spec, dict):
        return {"valid": False, "errors": ["spec must be a dict"], "capability_id": None}

    errors.extend(_scan_forbidden_keys(spec))

    cap_id = str(spec.get("capability_id") or "").strip().upper()
    cap = CAPABILITIES_BY_ID.get(cap_id)
    if not cap:
        errors.append(f"unknown or missing capability_id: {cap_id!r}")

    def _pos_num(name: str, lo: float, hi: float):
        val = spec.get(name)
        if val is None:
            errors.append(f"missing required field '{name}'")
            return
        try:
            num = float(val)
        except (TypeError, ValueError):
            errors.append(f"'{name}' must be numeric")
            return
        if not math.isfinite(num) or num < lo or num > hi:
            errors.append(f"'{name}'={num} out of bounds [{lo}, {hi}]")

    _pos_num("width", 64, MAX_WIDTH)
    _pos_num("height", 64, MAX_HEIGHT)
    _pos_num("fps", 1, MAX_FPS)
    _pos_num("duration_seconds", 0.1, MAX_DURATION_SECONDS)

    elements = spec.get("elements")
    if elements is not None:
        if not isinstance(elements, list):
            errors.append("'elements' must be a list")
        elif len(elements) > MAX_ELEMENTS:
            errors.append(f"too many elements: {len(elements)} > {MAX_ELEMENTS}")
        else:
            for idx, el in enumerate(elements):
                if not isinstance(el, dict):
                    errors.append(f"elements[{idx}] must be a dict")
                    continue
                kfs = el.get("keyframes")
                if kfs is not None:
                    if not isinstance(kfs, list) or len(kfs) > MAX_KEYFRAMES_PER_ELEMENT:
                        errors.append(f"elements[{idx}].keyframes exceeds {MAX_KEYFRAMES_PER_ELEMENT}")
                    else:
                        for j, kf in enumerate(kfs):
                            if isinstance(kf, dict) and "easing" in kf:
                                easing = str(kf["easing"]).strip().lower()
                                if easing not in ALLOWED_EASINGS:
                                    errors.append(f"elements[{idx}].keyframes[{j}] unknown easing {easing!r}")

    if cap:
        payload = spec.get("payload") if isinstance(spec.get("payload"), dict) else {}
        for req in cap["required_keys"]:
            if req not in payload and req not in spec:
                errors.append(f"capability {cap_id} requires '{req}' in payload")

    return {
        "valid": not errors,
        "errors": errors,
        "capability_id": cap_id or None,
        "renderer": cap["renderer"] if cap else None,
        "status": cap["status"] if cap else None,
        "blocker": cap["blocker"] if cap else None,
    }


def capability_summary() -> dict[str, Any]:
    """Return honest status counts across all 36 mandatory capabilities."""
    counts: dict[str, int] = {}
    groups: dict[str, int] = {}
    for row in ANIMATION_CAPABILITIES:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        groups[row["group"]] = groups.get(row["group"], 0) + 1
    return {
        "total": len(ANIMATION_CAPABILITIES),
        "by_status": counts,
        "by_group": groups,
    }
