"""Availability contract for the selected upstream repository integrations.

The four selected external repositories provide optional studio capabilities.
Each one is described here as a :class:`core.provider_runtime.ProviderSpec` so
health checks, diagnostics and routing share the same contract as the hosted
providers. This module never *calls* a capability; it reports whether the
capability is provisioned and enabled, with the reason for every ``False`` —
environment-variable names only, never values.

Capabilities:

* ``docuframe``           — pinned ``moiensaboohi/docuframe`` CLI (documentary
  research/render engine, kind ``video``);
* ``sadtalker``           — pinned ``OpenTalker/SadTalker`` presenter adapter
  (kind ``animation``; enabled only with PRESENTER_ENABLED and provisioned
  checkpoints);
* ``openvino_ltx``        — local ``Lightricks/LTX-Video`` text-to-video through
  OpenVINO GenAI (kind ``video``; zero-cost local inference);
* ``openhiggsfield``      — hosted generation client pinned to the
  ``wide-trace/open-higgsfield`` contract (kind ``image``/``video``;
  ``paid_metered`` — stays disabled unless explicitly authorized).
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
from pathlib import Path

from core import provider_runtime as pr

REPORT_SCHEMA = "studio.local_capabilities.v1"

DOCUFRAME_PINNED_COMMIT = "b984cd46c5d2c8f5e72e4395c2e106ddcab65952"
SADTALKER_PINNED_COMMIT = "ede53c597821f74383b1e5d4d217b1a18d36197d"
HIGGSFIELD_PINNED_COMMIT = "b16a0efe4d7e2707b56f8ccb02387fd2a9d2eddf"


def _env_set(*names: str) -> bool:
    return all(os.getenv(name, "").strip() for name in names)


def _sadtalker_provisioned() -> tuple[bool, str]:
    repo = Path(os.getenv("SADTALKER_DIR", "")).expanduser()
    if not str(os.getenv("SADTALKER_DIR", "")).strip():
        return False, "SADTALKER_DIR is not configured (adapter stays opt-in and disabled)."
    inference = repo / "inference.py"
    if not inference.is_file():
        return False, f"SadTalker inference.py not found under SADTALKER_DIR ({repo})."
    missing = [name for name in ("SadTalker_V0.0.2_256.safetensors", "mapping_00229-model.pth.tar")
               if not (repo / "checkpoints" / name).is_file()]
    if missing:
        return False, "SadTalker checkpoints missing: " + ", ".join(missing) + " (run scripts/download_models.sh)."
    return True, "SadTalker repository and pretrained checkpoints provisioned."


def capabilities() -> dict[str, dict]:
    """Build the capability report. No network access, no secret values."""
    report: dict[str, dict] = {}

    docuframe_path = shutil.which("docuframe")
    report["docuframe"] = {
        "spec": pr.ProviderSpec(
            provider_id="docuframe", kind="video", version=f"docuframe@{DOCUFRAME_PINNED_COMMIT[:8]}",
            license="upstream project terms; pinned checkout reviewed before production use",
            commercial_use=None, cost_class="local", hardware="cpu", media_formats=frozenset({"mp4", "srt", "vtt"}),
            required_env=("DOCUFRAME_TOOL_TIMEOUT",), timeout_seconds=3600.0, max_attempts=1, max_total_seconds=7200.0),
        "repository": "https://github.com/moiensaboohi/docuframe",
        "pinned_commit": DOCUFRAME_PINNED_COMMIT,
        "available": bool(docuframe_path),
        "enabled": bool(docuframe_path),
        "reason": docuframe_path or "docuframe CLI not installed (pip install -e <pinned checkout>[voice]).",
        "config_env_names": ["DOCUFRAME_TOOL_TIMEOUT"],
    }

    provisioned, reason = _sadtalker_provisioned()
    presenter_enabled = os.getenv("PRESENTER_ENABLED", "").strip().lower() in {"1", "true", "yes"}
    report["sadtalker"] = {
        "spec": pr.ProviderSpec(
            provider_id="sadtalker", kind="animation", version=f"sadtalker@{SADTALKER_PINNED_COMMIT[:8]}",
            license="upstream project terms; portrait and model-weight terms require review before publication",
            commercial_use=None, cost_class="local", hardware="gpu",
            media_formats=frozenset({"mp4"}),
            required_env=("SADTALKER_DIR", "PRESENTER_IMAGE", "PRESENTER_ENABLED"), timeout_seconds=3600.0,
            max_attempts=1, max_total_seconds=7200.0),
        "repository": "https://github.com/OpenTalker/SadTalker",
        "pinned_commit": SADTALKER_PINNED_COMMIT,
        "available": provisioned,
        "enabled": bool(provisioned and presenter_enabled),
        "reason": reason if not provisioned else (
            "provisioned; presenter generation is opt-in and currently disabled"
            if not presenter_enabled else "provisioned and enabled"),
        "config_env_names": ["SADTALKER_DIR", "PRESENTER_IMAGE", "PRESENTER_ENABLED", "SADTALKER_DEVICE", "SADTALKER_PYTHON"],
    }

    model_dir = Path(os.getenv("OPENVINO_LTX_MODEL_DIR", "")).expanduser()
    model_configured = bool(str(os.getenv("OPENVINO_LTX_MODEL_DIR", "")).strip()) and model_dir.is_dir()
    runtime_installed = importlib.util.find_spec("openvino_genai") is not None
    report["openvino-ltx"] = {
        "spec": pr.ProviderSpec(
            provider_id="openvino-ltx", kind="video", version="ltx-video@openvino-genai",
            license="upstream model licence (Lightricks/LTX-Video) reviewed before publication; local inference only",
            commercial_use=None, cost_class="local", hardware="gpu",
            media_formats=frozenset({"mp4"}),
            required_env=("OPENVINO_LTX_MODEL_DIR",), timeout_seconds=3600.0, max_attempts=1, max_total_seconds=7200.0),
        "repository": "https://github.com/Lightricks/LTX-Video (runtime: openvino.genai)",
        "pinned_commit": None,
        "available": bool(model_configured and runtime_installed),
        "enabled": bool(model_configured and runtime_installed),
        "reason": ("" if model_configured and runtime_installed else
                   "OPENVINO_LTX_MODEL_DIR is not an exported model folder; adapter fails closed and callers fall back."
                   if not model_configured else
                   "openvino_genai runtime not importable in this environment."),
        "config_env_names": ["OPENVINO_LTX_MODEL_DIR", "OPENVINO_DEVICE", "OPENVINO_ALLOW_CPU_FALLBACK"],
    }

    hosted_configured = _env_set("HF_API_BASE_URL", "HIGGSFIELD_API_KEY")
    report["openhiggsfield"] = {
        "spec": pr.ProviderSpec(
            provider_id="openhiggsfield", kind="video", version=f"openhiggsfield@{HIGGSFIELD_PINNED_COMMIT[:8]}",
            license="unknown: upstream has no LICENSE file at the pinned commit; platform terms apply",
            commercial_use=None, cost_class="paid_metered", hardware="remote",
            media_formats=frozenset({"mp4"}),
            required_env=("HF_API_BASE_URL", "HIGGSFIELD_API_KEY"), requires_authorization=True,
            timeout_seconds=30.0, max_attempts=2, max_total_seconds=900.0),
        "repository": "https://github.com/wide-trace/open-higgsfield",
        "pinned_commit": HIGGSFIELD_PINNED_COMMIT,
        "available": hosted_configured,
        "enabled": False,
        "reason": ("credentials configured; paid generation stays disabled unless explicitly "
                   "authorized by the standing zero-expenditure policy" if hosted_configured else
                   "not configured; the paid hosted client stays disabled."),
        "config_env_names": ["HF_API_BASE_URL", "HIGGSFIELD_API_KEY"],
    }
    return report


def report() -> dict:
    items = capabilities()
    return {
        "schema": REPORT_SCHEMA,
        "capabilities": {
            name: {
                "provider_id": entry["spec"].provider_id,
                "kind": entry["spec"].kind,
                "version": entry["spec"].version,
                "cost_class": entry["spec"].cost_class,
                "hardware": entry["spec"].hardware,
                "repository": entry["repository"],
                "pinned_commit": entry["pinned_commit"],
                "available": entry["available"],
                "enabled": entry["enabled"],
                "reason": entry["reason"],
                "config_env_names": entry["config_env_names"],
            }
            for name, entry in items.items()
        },
    }


def main() -> int:
    print(json.dumps(report(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
