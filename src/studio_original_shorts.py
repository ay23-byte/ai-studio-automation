"""Review-only bridge from Studio Controller to the existing Shorts editor.

Delegates to the already established scripts/render_standard_short_review.py
pipeline. Never generates a new script, bypasses editorial checks, or uploads.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys



def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validated_script(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > 100000:
        raise ValueError("Reviewed script is missing or exceeds 100 KB")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("scenes"), list) or not data["scenes"]:
        raise ValueError("Original Shorts requires a non-empty reviewed scene script")
    if len(data["scenes"]) > 40:
        raise ValueError("Original Shorts has too many scene records")
    for row in data["scenes"]:
        if not isinstance(row, dict) or not isinstance(row.get("say"), str) or not row["say"].strip():
            raise ValueError("Original Shorts requires narration for every scene")
    return data


def _rooted(root, file):
    root = Path(root).resolve(strict=True)
    file = Path(file).resolve(strict=True)
    if not file.is_relative_to(root):
        raise ValueError("Review package file escapes project workspace")
    return file


def _report(root, content_type, video, shared_package):
    from src.studio_controller import _media_gate
    from core import review_contract
    video = _rooted(root, video)
    shared_package = _rooted(root, shared_package)
    if not shared_package.is_dir():
        raise RuntimeError("Original Shorts review package missing")
    required = ("production_manifest.json", "review_decisions_template.json",
                "package_summary.json")
    for name in required:
        if not (shared_package / name).is_file():
            raise RuntimeError("Original Shorts review package lacks " + name)
    summary = json.loads((shared_package / "package_summary.json").read_text(encoding="utf-8"))
    if not isinstance(summary, dict) or summary.get("status") not in ("REVIEW_REQUIRED", "REVIEW"):
        raise RuntimeError("Original Shorts package failed a required review or QA gate")
    media = _media_gate(video, content_type)
    return {"editorial": "REVIEW_REQUIRED", "release_eligible": False,
            "upload": "DISABLED",
            "path": str(video), "video_sha256": _hash(video),
            "shared_package": str(shared_package),
            "quality_report": media["quality_report"],
            "technical": media["technical"]}


def verify_review(root, content_type, record):
    if not isinstance(record, dict) or record.get("release_eligible") is not False:
        raise ValueError("Only review-held artifacts can be reused")
    path = _rooted(root, record["path"])
    if _hash(path) != record.get("video_sha256"):
        raise RuntimeError("Original Shorts review MP4 changed after approval-bound checkpoint")
    return _report(root, content_type, path, record["shared_package"])


def build_review(script_path, workspace, *, content_type, language, voice_gender):
    if content_type != "general_short":
        raise ValueError("Unsupported original Shorts output profile")
    if language not in ("english", "hindi", "hinglish") or voice_gender not in ("male", "female"):
        raise ValueError("Unsupported original Shorts narration voice")
    root = Path(workspace).resolve(strict=True)
    script_path = _rooted(root, script_path)
    script = _validated_script(script_path)
    output = root / "original_shorts_review"
    output.mkdir(parents=True, exist_ok=True)
    # The review CLI explicitly has no YouTube upload branch. Original
    # scripts remain subject to the existing editorial and source gates.
    args = [sys.executable, "-m", "scripts.render_standard_short_review",
            "--script", str(script_path), "--language", language,
            "--voice-gender", voice_gender, "--output-dir", str(output)]
    from src.code_video_isolation import isolation_timeout, pipeline_budget, run_bounded_command
    import os
    # The 120s scene allowance covered rendering but left no room for the
    # footage search (60s + 45s grace) and one download (20s connect + 120s
    # read). Reserve both once per scene, never once per candidate or retry.
    # Keep ten minutes of the one-hour job for setup and review evidence.
    words = sum(len(row["say"].split()) for row in script["scenes"])
    budget = pipeline_budget(
        scenes=len(script["scenes"]),
        video_seconds=round(words / 2.6),
        per_scene_seconds=120 + (60 + 45) + (20 + 120),
    )
    render_budget = isolation_timeout(min(budget, 50 * 60))
    restricted = {name: os.environ[name] for name in
                  ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR",
                   "LANG", "TMPDIR", "TEMP", "FFMPEG_BINARY", "FFPROBE_BINARY",
                   "GEMINI_API_KEY", "PIXABAY_API_KEY", "PEXELS_API_KEY",
                   "VECTEEZY_PROJECT_MANIFEST", "VECTEEZY_PROJECT_ID",
                   # Narration engine selection is operator configuration, not
                   # a secret: without these the child process always demands
                   # chatterbox and environments without it cannot narrate.
                   "TTS_ENGINE", "TTS_REQUIRE_ENGINE", "TTS_VOICE",
                   "TTS_RATE", "TTS_PITCH", "ALLOW_CHATTERBOX_ON_CI",
                   "TTS_REJECT_ROBOTIC_FALLBACK",
                   "EDGE_TTS_TIMEOUT_SECONDS", "EDGE_TTS_VOICE_PASSES",
                   "EDGE_TTS_VOICE_RETRY_SECONDS",
                   # Timeout policy is operator configuration too: a child that renders, mixes and probes
                   # must inherit the same budget the parent is working to, or the two disagree and the
                   # inner limit fires first with a message that blames the wrong stage.
                   "ISOLATED_RENDERER_TIMEOUT_SECONDS", "FFMPEG_TIMEOUT_SECONDS",
                   "EXTERNAL_TOOL_TIMEOUT_SECONDS",
                   # Keep the CI chatterbox guard active inside the child.
                   "CI", "GITHUB_ACTIONS")
                  if name in os.environ}
    # Match the scheduled Short in the isolated preview. Explicit manual
    # delivery settings remain authoritative for auditions.
    if restricted.get("TTS_ENGINE", "").lower() == "edge" and not any(
            os.getenv(k) for k in ("TTS_RATE", "TTS_PITCH", "TTS_FIXED_DELIVERY")):
        from core.edge_delivery import PROFILES
        restricted.update(TTS_DELIVERY_PROFILE="general_shorts", STUDIO_EDGE_CADENCE="general_shorts",
                          TTS_PROSODY_PROFILE="contextual",
                          TTS_PAUSE_SCALE=str(PROFILES["general_shorts"].pause_scale))
    # Avoid silently inventing a successful package: inspect the real output.
    before = set(output.glob("shorts_*/video.mp4"))
    run_bounded_command(args, timeout=render_budget, env=restricted,
                        cwd=Path(__file__).resolve().parents[1])
    after = set(output.glob("shorts_*/video.mp4")) - before
    if len(after) != 1:
        raise RuntimeError("Original Shorts did not create exactly one new reviewed MP4")
    video = after.pop()
    return _report(root, content_type, video, video.parent / "shared_review_package")
