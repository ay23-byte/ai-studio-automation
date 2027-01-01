"""Dependency preflight checks that never require a paid service."""
from __future__ import annotations

import importlib.util
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .config import ROOT, V2Config
from .errors import DependencyError


@dataclass
class DependencyReport:
    status: str
    checks: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"status": self.status, "checks": self.checks}

    def failed(self) -> list[str]:
        return [c["name"] for c in self.checks if c["status"] == "FAIL"]


def _binary(name: str) -> dict:
    path = shutil.which(name)
    return {"name": name, "status": "PASS" if path else "FAIL",
            "detail": path or f"{name} not found on PATH"}


def _module(name: str, *, required: bool = False) -> dict:
    present = importlib.util.find_spec(name) is not None
    status = "PASS" if present else ("FAIL" if required else "WARN")
    return {"name": f"python:{name}", "status": status,
            "detail": "installed" if present else "not installed (optional)"}


def _disk_space(path: Path, *, warn_gb: float = 5.0, fail_gb: float = 1.0) -> dict:
    probe = Path(path)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(str(probe))
        free_gb = usage.free / (1024 ** 3)
    except OSError as exc:
        return {"name": "disk_space", "status": "WARN",
                "detail": f"could not determine free disk space: {exc}"}
    if free_gb < fail_gb:
        status = "FAIL"
    elif free_gb < warn_gb:
        status = "WARN"
    else:
        status = "PASS"
    return {"name": "disk_space", "status": status,
            "detail": f"{free_gb:.1f} GB free (warn<{warn_gb:g}GB, fail<{fail_gb:g}GB)"}


def _renderer_availability() -> list[dict]:
    checks = []
    # Optional renderers: reported as WARN when unavailable (graceful degradation),
    # PASS when installed. They are not hard-required by the V2 pipeline.
    for mod, label in (("manim", "renderer:manim"), ("bpy", "renderer:blender"), ("cairosvg", "renderer:cairosvg")):
        present = importlib.util.find_spec(mod) is not None
        checks.append({"name": label, "status": "PASS" if present else "WARN",
                       "detail": "installed" if present else "not installed (optional renderer)"})
    return checks


def check_dependencies(config: V2Config) -> DependencyReport:
    checks = [_binary(config.ffmpeg_binary)]
    ffprobe = shutil.which(config.ffprobe_binary)
    checks.append({"name": config.ffprobe_binary, "status": "PASS" if ffprobe else "WARN",
                   "detail": ffprobe or "ffprobe absent; ffmpeg -i fallback will be used"})
    checks.extend([
        _module("PIL"),
        _module("requests"),
        _module("numpy"),
        _module("edge_tts"),
    ])
    font = ROOT / "assets" / "fonts" / "NotoSans-Regular.ttf"
    checks.append({"name": "font:NotoSans", "status": "PASS" if font.is_file() else "WARN",
                   "detail": str(font.relative_to(ROOT)) if font.is_file() else "falling back to PIL default font"})
    # Resource / renderer preflight (Phase 1: dependency reliability + resource management).
    checks.append(_disk_space(Path(config.output_dir)))
    checks.extend(_renderer_availability())
    failed = [c for c in checks if c["status"] == "FAIL"]
    return DependencyReport("FAIL" if failed else "PASS", checks)


def require_dependencies(config: V2Config) -> DependencyReport:
    report = check_dependencies(config)
    if report.status != "PASS":
        raise DependencyError("Required dependencies are missing: " + ", ".join(report.failed()),
                              details=report.as_dict())
    return report
