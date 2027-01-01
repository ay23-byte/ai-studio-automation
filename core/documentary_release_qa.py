"""Fail-closed final documentary QA bound to the exact Stage 5 MP4."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.ffmpeg_utils import ffmpeg_bin
from core.release_certification import probe_release_video

_BLACK = re.compile(r"black_start:\s*([0-9.]+)\s+black_end:\s*([0-9.]+)")
_SILENCE = re.compile(r"silence_start:\s*([0-9.]+).*?silence_duration:\s*([0-9.]+)")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def certify_release_candidate(video_path: str | Path, build_dir: str | Path) -> dict[str, Any]:
    """Validate Stage 5 evidence, runtime, technical profile and long black/silence gaps.

    This is a machine QA certificate, not a claim that automated checks prove
    factual truth, rights ownership, storytelling quality or natural narration.
    """
    video = Path(video_path).resolve()
    root = Path(build_dir).resolve()
    blockers: list[str] = []
    warnings: list[str] = []
    checks: list[dict[str, Any]] = []

    finishing_path = root / "documentary_finishing_report.json"
    finishing: dict[str, Any] = {}
    if not finishing_path.is_file():
        blockers.append("Stage 5 documentary_finishing_report.json is missing.")
    else:
        try:
            finishing = json.loads(finishing_path.read_text(encoding="utf-8"))
            if not isinstance(finishing, dict):
                raise ValueError("report must be a JSON object")
            if finishing.get("status") != "PASS":
                blockers.append("Stage 5 finishing report status is not PASS.")
            if finishing.get("video_file") != video.name:
                blockers.append("Stage 5 finishing report is bound to a different MP4 filename.")
            if int(finishing.get("video_size_bytes") or 0) != (video.stat().st_size if video.is_file() else -1):
                blockers.append("Stage 5 finishing report byte size does not match the exact release MP4.")
            if finishing.get("human_visual_review_required") is not True:
                warnings.append("Stage 5 report does not explicitly retain the human visual-review limitation.")
            if finishing.get("human_audio_visual_sync_review_required") is not True:
                warnings.append("Stage 5 report does not explicitly retain the human A/V-sync limitation.")
            checks.append({"name": "stage5_finishing_report", "status": "PASS" if not blockers else "FAIL"})
        except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            blockers.append(f"Stage 5 finishing report cannot be read: {type(exc).__name__}: {exc}")

    if not video.is_file() or video.stat().st_size <= 100_000:
        blockers.append("Final documentary MP4 is missing or unexpectedly small.")
        probe: dict[str, Any] = {}
    else:
        try:
            probe = probe_release_video(video)
            duration = float(probe.get("duration_seconds") or 0)
            if not 18 * 60 <= duration <= 30 * 60:
                blockers.append(f"Final programme runtime {duration / 60:.2f} minutes is outside 18–30 minutes.")
            if (probe.get("width"), probe.get("height")) != (1920, 1080):
                blockers.append("Final MP4 must be exactly 1920×1080.")
            if probe.get("video_codec") != "h264" or probe.get("audio_codec") != "aac":
                blockers.append("Final MP4 must use H.264 video and AAC audio.")
            if float(probe.get("frame_rate") or 0) < 29.5:
                blockers.append("Final MP4 frame rate is below 29.5 fps.")
            checks.append({"name": "final_mp4_profile_and_runtime", "status": "PASS" if not blockers else "FAIL",
                           "duration_seconds": duration, "sha256": _sha256(video)})
        except Exception as exc:
            probe = {}
            blockers.append(f"Final MP4 technical probe failed: {type(exc).__name__}: {exc}")

    scan: dict[str, Any] = {"black_intervals": [], "silence_intervals": []}
    if video.is_file():
        try:
            result = subprocess.run(
                [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(video),
                 "-vf", "blackdetect=d=2:pix_th=0.10",
                 "-af", "silencedetect=n=-55dB:d=10",
                 "-f", "null", "-"],
                capture_output=True, text=True, timeout=3600, check=False,
            )
            log = (result.stderr or "") + "\n" + (result.stdout or "")
            scan["black_intervals"] = [
                {"start": float(a), "end": float(b), "duration": round(float(b) - float(a), 3)}
                for a, b in _BLACK.findall(log)
            ]
            scan["silence_intervals"] = [
                {"start": float(a), "duration": float(b)}
                for a, b in _SILENCE.findall(log)
            ]
            if result.returncode != 0:
                blockers.append(f"FFmpeg black/silence scan exited with code {result.returncode}.")
            if any(item["duration"] >= 5.0 for item in scan["black_intervals"]):
                blockers.append("Final MP4 contains a black interval of at least 5 seconds.")
            if any(item["duration"] >= 30.0 for item in scan["silence_intervals"]):
                blockers.append("Final MP4 contains a silence interval of at least 30 seconds.")
            if any(item["duration"] >= 10.0 for item in scan["silence_intervals"]):
                warnings.append("One or more silence intervals are at least 10 seconds; inspect context.")
            checks.append({"name": "black_and_silence_scan", "status": "PASS" if result.returncode == 0 else "FAIL"})
        except (OSError, subprocess.SubprocessError) as exc:
            blockers.append(f"FFmpeg black/silence scan failed: {type(exc).__name__}: {exc}")

    certificate = {
        "schema_version": 1,
        "status": "CERTIFIED" if not blockers else "BLOCKED",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "video_file": video.name,
        "video_path": str(video),
        "video_size_bytes": video.stat().st_size if video.is_file() else 0,
        "video_sha256": _sha256(video) if video.is_file() else None,
        "video_metadata": probe,
        "stage5_finishing_report_sha256": _sha256(finishing_path) if finishing_path.is_file() else None,
        "black_silence_scan": scan,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "privacy_contract": {"required": "private", "scheduled": False},
        "limitations": [
            "Machine QA cannot establish factual truth, historical authenticity, legal rights ownership or storytelling quality.",
            "Black/silence detection identifies technical intervals; intentional artistic choices still need context.",
            "A successful certificate does not replace listening to the complete programme or checking representative frames.",
        ],
    }
    (root / "documentary_release_qa.json").write_text(
        json.dumps(certificate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return certificate
