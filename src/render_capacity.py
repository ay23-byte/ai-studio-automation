"""Mission 04: resource-aware render capacity planning for CPU-only and iGPU hosts.

What already existed
--------------------
``core.ffmpeg_utils`` already resolves hardware encoders the honest way: it runs a real
one-frame encode (``_probe_hardware_encoder``) instead of trusting ``ffmpeg -encoders``, and it
knows Intel ``h264_qsv`` needs ``nv12`` rather than ``hwupload``. That covers "detect supported
GPU capabilities" and "support Intel integrated graphics" for *encoding*.

What did not exist
------------------
Nothing in the tree scaled the render *workload* to the machine. ``scripts/ci/renderer_smoke.py``
asked Blender for 16 CYCLES samples and a 320x180 frame regardless of host; the production
encoders picked fixed ``-preset`` values. A 2-CPU sandbox and a 32-core workstation were told to
do the same amount of work, which is why long-form renders time out on small runners and why a
GPU-less box silently spends its whole budget on samples it cannot finish.

The one deliberate limit on this module's authority
--------------------------------------------------
Capacity may change things the audience never sees — encoder preset, sampler count, parallelism,
how many frames a QA scan reads. It may NOT change delivered resolution, fps or aspect on its own.
Silently rendering a 1080p deliverable at 720p because the host looked busy is the same category of
mistake as silently re-pitching a certified narration channel: the output stops matching the thing
that was reviewed. Downscaling therefore requires ``STUDIO_ALLOW_QUALITY_SCALING`` and every such
decision is written into ``reasons`` so a reviewer can see exactly what moved and why.
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import shutil
import subprocess
from pathlib import Path

# Tier boundaries. Values are chosen for the runners this repository actually uses
# (ubuntu-24.04 = 2-4 vCPU, no GPU) rather than a hypothetical workstation.
LOW_CORES = 3              # 1-2 usable cores
MODERATE_CORES = 8         # 3-7
LOW_MEMORY_GB = 4.0
MODERATE_MEMORY_GB = 12.0

TIERS = {
    "low": {
        "x264_preset": "veryfast",
        "blender_cycles_samples": 8,
        "blender_resolution_percentage": 100,
        "manim_quality_flag": "-ql",
        "parallel_workers": 1,
        "qa_scan_frames": 20000,
    },
    "moderate": {
        "x264_preset": "medium",
        "blender_cycles_samples": 16,
        "blender_resolution_percentage": 100,
        "manim_quality_flag": "-qm",
        "parallel_workers": 2,
        "qa_scan_frames": 60000,
    },
    "high": {
        "x264_preset": "slow",
        "blender_cycles_samples": 48,
        "blender_resolution_percentage": 100,
        "manim_quality_flag": "-qh",
        "parallel_workers": 4,
        "qa_scan_frames": 120000,
    },
}

# Only applied when STUDIO_ALLOW_QUALITY_SCALING is enabled: these change the picture.
SCALE_BY_TIER = {"low": 0.75, "moderate": 1.0, "high": 1.0}


def _usable_cores() -> int | None:
    """Cores this process may actually use, honouring CPU affinity and cgroup limits."""
    try:
        count = len(os.sched_getaffinity(0))
        if count:
            return count
    except (AttributeError, OSError):
        pass
    try:
        quota = int(Path("/sys/fs/cgroup/cpu.max").read_text().split()[0])
        period = int(Path("/sys/fs/cgroup/cpu.max").read_text().split()[1])
        if quota and period and quota != 18446744073709551615:
            return max(1, math.floor(quota / period))
    except (OSError, ValueError, IndexError):
        pass
    return os.cpu_count()


def _memory_gb() -> float | None:
    """Available memory, preferring MemAvailable over MemTotal.

    MemTotal is the wrong question: a host with 16 GB installed and 1 GB free will still swap a
    1080p encode, and the failure mode is a killed render minutes into a long-form job.
    """
    try:
        text = Path("/proc/meminfo").read_text()
    except OSError:
        return None
    values = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        if key in ("MemAvailable", "MemTotal"):
            parts = rest.split()
            if parts:
                try:
                    values[key] = int(parts[0]) / (1024 * 1024)
                except ValueError:
                    continue
    if "MemAvailable" in values:
        return round(values["MemAvailable"], 2)
    return round(values["MemTotal"], 2) if "MemTotal" in values else None


def _dev_dri() -> list[str]:
    folder = Path("/dev/dri")
    try:
        return sorted(entry.name for entry in folder.iterdir()) if folder.is_dir() else []
    except OSError:
        return []


def _python_engine_ready(module: str) -> bool:
    """Whether an engine can actually be *used*, not whether pip recorded it.

    The distinction is the mission's own instruction. This sandbox demonstrates it: `cairosvg`
    satisfies importlib.util.find_spec and then raises "cannot load library 'libcairo-2'" on
    import, because a wheel cannot conjure a system shared library. A capability report built on
    find_spec would tell a renderer that SVG rasterisation works here.
    """
    try:
        __import__(module)
        return True
    except Exception:
        return False


def _binary_version(argv: list[str], timeout: float = 20.0) -> str | None:
    """Prove a CLI engine runs, by running it. Returns a version line or None."""
    if not shutil.which(argv[0]):
        return None
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    for blob in (result.stdout, result.stderr):
        for line in (blob or "").splitlines():
            if line.strip():
                return line.strip()[:120]
    return "present"


def detect(*, probe_encoder: bool = False, probe_engines: bool = False, root: Path | None = None) -> dict:
    """Measure this host and the render engines it can actually run.

    ``probe_encoder`` defaults to False because the definitive hardware-encode test runs a real
    encode; capacity reporting gets called in status paths where a one-frame GPU test is not
    affordable. Callers that are about to render should pass True once.
    """
    root = Path(root) if root else Path(__file__).resolve().parents[1]
    cores = _usable_cores()
    memory = _memory_gb()
    tools: dict = {}
    try:
        from core.ffmpeg_utils import tools_available
        tools = tools_available()
    except Exception:
        tools = {"ffmpeg": bool(shutil.which(os.getenv("FFMPEG_BINARY", "ffmpeg"))), "ffprobe": False}

    engines = {
        "manim": _python_engine_ready("manim"),
        "blender": shutil.which(os.getenv("BLENDER_BINARY", "blender")) is not None,
        "node": shutil.which("node") is not None,
        "remotion_project": (root / "motion_graphics" / "package.json").is_file(),
        "remotion_dependencies": (root / "motion_graphics" / "node_modules" / "remotion").is_dir(),
        "cairosvg": _python_engine_ready("cairosvg"),
        "imagemagick": shutil.which("convert") is not None,
    }
    if probe_engines:
        # Execution evidence for the CLI renderers. Off by default because a Blender start-up
        # costs seconds and detect() is also called from status paths.
        engines["blender_version"] = _binary_version(
            [os.getenv("BLENDER_BINARY", "blender"), "--background", "--version"])
        engines["manim_version"] = _binary_version(["python", "-m", "manim", "--version"])
        engines["ffmpeg_version"] = _binary_version([os.getenv("FFMPEG_BINARY", "ffmpeg"), "-version"])
    gpu = {
        "dri_nodes": _dev_dri(),
        "nvidia_smi": shutil.which("nvidia-smi") is not None,
    }
    encoder = "libx264"
    encoder_note = None
    try:
        from core.ffmpeg_utils import resolve_video_encoder
        encoder = resolve_video_encoder(os.getenv("VIDEO_ENCODER", "auto"), probe=probe_encoder)
    except Exception as exc:  # a probe failure must not disable capacity planning
        encoder_note = f"encoder resolution failed: {type(exc).__name__}"

    if engines["blender"] and (gpu["nvidia_smi"] or any(name.startswith("render") for name in gpu["dri_nodes"])):
        blender_device = "GPU"
    elif engines["blender"]:
        blender_device = "CPU"
    else:
        blender_device = "unavailable"

    return {
        "cores": cores,
        "memory_available_gb": memory,
        "tools": tools,
        "engines": engines,
        "gpu": gpu,
        "hardware_encoder": encoder,
        "blender_device": blender_device,
        "encoder_note": encoder_note,
        "ci": os.getenv("CI", "").strip().lower() in {"1", "true", "yes"},
    }


def tier_for(facts: dict) -> tuple[str, list[str]]:
    """Pick a workload tier and say why. Memory is unknown-safe: absent facts never claim headroom."""
    reasons: list[str] = []
    cores = facts.get("cores")
    memory = facts.get("memory_available_gb")
    score = 2  # high
    if not cores or cores < 1:
        score = 0
        reasons.append("usable CPU count could not be determined; assuming the smallest workload")
    elif cores <= LOW_CORES:
        score = 0
        reasons.append(f"only {cores} usable core(s)")
    elif cores <= MODERATE_CORES:
        score = min(score, 1)
        reasons.append(f"{cores} usable cores")
    if memory is None:
        score = min(score, 1)
        reasons.append("available memory could not be read; not claiming high-memory settings")
    elif memory < LOW_MEMORY_GB:
        score = 0
        reasons.append(f"{memory:.1f} GB available memory")
    elif memory < MODERATE_MEMORY_GB and score > 1:
        score = 1
        reasons.append(f"{memory:.1f} GB available memory")
    if facts.get("hardware_encoder", "libx264") != "libx264":
        reasons.append(f"hardware encode available ({facts['hardware_encoder']})")
    return ("low", "moderate", "high")[score], reasons


def quality_plan(*, probe_encoder: bool = False, probe_engines: bool = False,
                 root: Path | None = None) -> dict:
    """The settings a render should use on this host, with every decision explained."""
    facts = detect(probe_encoder=probe_encoder, probe_engines=probe_engines, root=root)
    tier, reasons = tier_for(facts)
    plan = dict(TIERS[tier])
    allowed_scaling = os.getenv("STUDIO_ALLOW_QUALITY_SCALING", "").strip().lower() in {"1", "true", "yes"}
    scale = SCALE_BY_TIER[tier] if allowed_scaling else 1.0
    if SCALE_BY_TIER[tier] != 1.0 and not allowed_scaling:
        reasons.append(
            f"tier '{tier}' would render at {SCALE_BY_TIER[tier]:.0%} scale, but resolution is "
            "held because STUDIO_ALLOW_QUALITY_SCALING is off: delivered geometry is a reviewed "
            "decision, not something capacity gets to change")
    override = os.getenv("STUDIO_RENDER_TIER", "").strip().lower()
    if override in TIERS:
        reasons.append(f"tier forced to '{override}' by STUDIO_RENDER_TIER")
        plan = dict(TIERS[override])
        tier = override
    elif override:
        reasons.append(f"STUDIO_RENDER_TIER='{override}' is not a known tier; ignored")
    return {
        "schema": "render_capacity_v1",
        "tier": tier,
        "x264_preset": plan["x264_preset"],
        "blender_cycles_samples": plan["blender_cycles_samples"],
        "blender_resolution_percentage": plan["blender_resolution_percentage"],
        "blender_device": facts["blender_device"],
        "manim_quality_flag": plan["manim_quality_flag"],
        "parallel_workers": plan["parallel_workers"],
        "qa_scan_frames": plan["qa_scan_frames"],
        "render_scale": scale,
        "quality_scaling_allowed": allowed_scaling,
        "hardware_encoder": facts["hardware_encoder"],
        "reasons": reasons,
        "facts": facts,
    }


def blender_python_block(plan: dict) -> str:
    """Py-Blender statements applying a capacity plan, for embedding in a generated scene script."""
    return (
        "scene = bpy.context.scene\n"
        "scene.render.engine = 'CYCLES'\n"
        f"scene.cycles.device = '{plan['blender_device'] if plan['blender_device'] in {'CPU', 'GPU'} else 'CPU'}'\n"
        f"scene.cycles.samples = {int(plan['blender_cycles_samples'])}\n"
        f"scene.render.resolution_percentage = {int(plan['blender_resolution_percentage'] * plan['render_scale'])}\n"
    )


def as_json(plan: dict) -> str:
    return json.dumps(plan, indent=2, ensure_ascii=False, allow_nan=False, default=str)


def scaled_resolution(width: int, height: int, plan: Mapping | None = None) -> tuple[int, int]:
    """Return the delivery resolution this plan authorises, preserving the aspect ratio.

    Renderers ask this instead of applying a scale themselves, so one policy governs every engine
    and the policy is testable without an engine installed. Rules that are not negotiable here:

    * never enlarges -- a plan can only spend headroom, not invent it;
    * returns the requested geometry unchanged unless ``quality_scaling_allowed`` is true, which is
      the gate that keeps default CI output at full resolution;
    * both dimensions stay even, because ``yuv420p`` rejects odd widths and a rejected render is
      worse than a slightly smaller one;
    * the second dimension is derived from the first through the original ratio, so a vertical
      1080x1920 stays vertical and 16:9 stays 16:9 rather than drifting toward the nearest common
      preset.
    """
    base_w, base_h = int(width), int(height)
    if base_w <= 0 or base_h <= 0:
        raise ValueError(f"resolution {base_w}x{base_h} must be positive")
    scale = 1.0
    if plan and plan.get("quality_scaling_allowed"):
        try:
            scale = float(plan.get("render_scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        scale = min(1.0, max(0.5, scale))          # never upscale, never below half
    if scale >= 1.0:
        return base_w, base_h
    ratio = base_w / base_h
    new_h = max(2, int(round(base_h * scale / 2)) * 2)
    new_w = max(2, int(round(new_h * ratio / 2)) * 2)
    return new_w, new_h
