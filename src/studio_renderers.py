"""Common renderer abstraction for the unified studio (mission §5.5).

Each renderer exposes its capabilities, dependencies, resource
requirements, supported formats and a verification probe.  Scene-kind
routing reuses the validated semantics of ``src.code_video_router`` for the
Manim/Blender/SVG/native backends; renderers without a backend yet are
registered as unavailable instead of being silently substituted.
"""
from __future__ import annotations

import importlib.util
import shutil
from dataclasses import asdict, dataclass, field

SUPPORTED_ASPECTS = ("9:16", "16:9", "1:1")


@dataclass(frozen=True)
class RendererSpec:
    id: str
    display_name: str
    scene_kinds: tuple
    binaries: tuple = ()
    modules: tuple = ()
    supported_formats: tuple = ("mp4",)
    supported_aspects: tuple = ("9:16", "16:9")
    min_disk_mb: int = 100
    implemented: bool = True
    notes: str = ""

    def as_dict(self) -> dict:
        data = asdict(self)
        for key in ("scene_kinds", "binaries", "modules", "supported_formats",
                    "supported_aspects"):
            data[key] = list(data[key])
        return data


RENDERERS: dict[str, RendererSpec] = {
    "native": RendererSpec(
        "native", "Native Python/FFmpeg renderer",
        ("wave", "bars", "timeline", "orbit", "generic"),
        binaries=("ffmpeg", "ffprobe"),
        notes="Built-in declarative renderer; no model-generated code."),
    "manim": RendererSpec(
        "manim", "Manim scientific animation",
        ("wave",),
        modules=("manim",),
        binaries=("ffmpeg",),
        min_disk_mb=500,
        notes="Only validated sine parameters (amplitude/frequency/phase)."),
    "blender": RendererSpec(
        "blender", "Blender 3D orbit renderer",
        ("orbit",),
        binaries=("ffmpeg",),
        modules=("bpy",),
        min_disk_mb=1000,
        notes="Only validated orbit parameters (radius/cycles/inclination); "
              "renders through the bpy Python module."),
    "svg": RendererSpec(
        "svg", "SVG chart/diagram renderer",
        ("bars", "timeline", "line", "chart", "text", "diagram"),
        binaries=("ffmpeg",),
        modules=("cairosvg",),
        notes="Deterministic vector charts, timelines, line charts, text "
              "panels and diagrams encoded to MP4."),
    "map": RendererSpec(
        "map", "Schematic map renderer",
        ("map",),
        binaries=("ffmpeg",),
        modules=("cairosvg",),
        notes="Schematic source-attributed maps; no licensed basemap data."),
    "docuframe": RendererSpec(
        "docuframe", "Docuframe documentary renderer",
        ("documentary",),
        modules=("src.code_video_docuframe_run",),
        binaries=("ffmpeg",),
        min_disk_mb=2000,
        notes="Review-gated documentary assembly from approved stills."),
    "archival": RendererSpec(
        "archival", "Licensed archival media renderer",
        ("footage",),
        binaries=("ffmpeg",),
        implemented=False,
        notes="No licensed archival ingestion pipeline yet; requires footage "
              "with provenance records."),
    "generated": RendererSpec(
        "generated", "Generated visual asset renderer",
        ("generated",),
        binaries=("ffmpeg",),
        notes="AI-generated stills/clips with licence records."),
    "html": RendererSpec(
        "html", "HTML/CSS graphic renderer",
        ("graphic",),
        binaries=("ffmpeg",),
        implemented=False,
        notes="Not implemented yet; safe static HTML/CSS only when built "
              "(no script execution)."),
    "character": RendererSpec(
        "character", "Character animation renderer",
        ("character",),
        binaries=("ffmpeg",),
        modules=("PIL",),
        min_disk_mb=400,
        notes="Deterministic vector characters drawn from validated "
              "appearance specs; origins must be original or attributed."),
}

# Scene kinds routed by the existing validated router.
_ROUTED_KINDS = {"wave": "manim", "orbit": "blender", "bars": "svg",
                 "timeline": "svg", "line": "svg", "chart": "svg",
                 "text": "svg", "diagram": "svg"}


def get_renderer(renderer_id: str) -> RendererSpec:
    try:
        return RENDERERS[renderer_id]
    except KeyError:
        raise ValueError(f"Unknown renderer {renderer_id!r}; "
                         f"expected one of {sorted(RENDERERS)}") from None


def select_renderer(scene_kind: str, *, vertical: bool = True) -> str:
    """Select the renderer for a scene kind.

    Mirrors ``src.code_video_router.select`` for wave/orbit/bars/timeline
    (including its strict parameter-label requirements, which are enforced
    at render time) and maps the remaining kinds to their registry entry.
    Unknown kinds fall back to ``native`` exactly like the existing router.
    """
    if scene_kind in _ROUTED_KINDS:
        return _ROUTED_KINDS[scene_kind]
    if scene_kind in RENDERERS:
        return scene_kind
    for spec in RENDERERS.values():
        if scene_kind in spec.scene_kinds:
            return spec.id
    return "native"


def probe_renderer(spec: RendererSpec) -> dict:
    """Verify one renderer's dependencies without executing it."""
    checks = []
    if not spec.implemented:
        checks.append({"name": "backend", "status": "FAIL",
                       "detail": "renderer backend not implemented"})
    for binary in spec.binaries:
        path = shutil.which(binary)
        checks.append({"name": f"binary:{binary}", "status": "PASS" if path else "FAIL",
                       "detail": path or f"{binary} not found on PATH"})
    for module in spec.modules:
        present = importlib.util.find_spec(module) is not None
        checks.append({"name": f"python:{module}", "status": "PASS" if present else "FAIL",
                       "detail": "installed" if present else "not installed"})
    available = spec.implemented and all(
        check["status"] == "PASS" for check in checks)
    return {
        "renderer": spec.id,
        "display_name": spec.display_name,
        "implemented": spec.implemented,
        "available": available,
        "checks": checks,
        "supported_aspects": list(spec.supported_aspects),
        "supported_formats": list(spec.supported_formats),
        "min_disk_mb": spec.min_disk_mb,
        "notes": spec.notes,
    }


def probe_renderers() -> list[dict]:
    """Verification results for every registered renderer."""
    return [probe_renderer(spec) for spec in RENDERERS.values()]


def renderer_capabilities() -> dict:
    """Capability summary used by the planner and diagnostics."""
    return {
        "renderers": [spec.as_dict() for spec in RENDERERS.values()],
        "verification": probe_renderers(),
        "square_1_1_supported": any(
            "1:1" in spec.supported_aspects for spec in RENDERERS.values()),
    }
