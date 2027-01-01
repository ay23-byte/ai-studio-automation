"""Shared evidence-bound quality report for studio outputs.

A technically valid video is never treated as editorial or release approval.
Reuse the existing review contract for strict stream probing and full decoding.
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from core import review_contract as contract
from core import review_packaging as packaging
from src.production_v2.subtitles import parse_srt

CONTENT_MODES = {"documentary": "longform",
                 "general_short": "shortform",
                 "news_short": "daily_news",
                 "physics_short": "shortform",
                 "historical_short": "shortform",
                 "storytelling_short": "shortform",
                 "storytelling_long": "longform"}


def _hash(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def check_captions(path, duration):
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return {"status": "FAIL", "issues": ["Caption file is missing or empty"], "cues": 0}
    if path.stat().st_size > 2_000_000:
        return {"status": "FAIL", "issues": ["Caption file exceeds limit"], "cues": 0}
    try:
        raw = path.read_text(encoding="utf-8-sig")
        cues = parse_srt(raw)
    except (OSError, UnicodeError, ValueError, IndexError) as exc:
        return {"status": "FAIL", "issues": ["Cannot parse SRT: " + type(exc).__name__], "cues": 0}
    issues = []
    blocks = [x for x in raw.replace("\r\n", "\n").strip().split("\n\n") if x.strip()]
    if not cues or len(cues) != len(blocks):
        issues.append("Malformed or missing SRT cues")
    prev = 0.0
    for index, (start, end, text) in enumerate(cues, 1):
        if start < prev - 0.001 or start < 0 or end <= start or end > duration + 0.3:
            issues.append(f"Invalid caption timing at cue {index}")
        if not text.strip() or len(text) > 150:
            issues.append(f"Unreadable caption text at cue {index}")
        prev = end
    return {"status": "FAIL" if issues else "PASS", "issues": issues[:20], "cues": len(cues)}


def inspect(video, content_type, *, captions=None, report_file=None):
    if content_type not in CONTENT_MODES:
        raise ValueError("Unknown quality profile")
    video = Path(video)
    mode = CONTENT_MODES[content_type]
    status, details, failures = packaging.technical_findings(video.parent, mode, video)
    checks = {"technical": status, "audio": "REVIEW", "captions": "REVIEW",
              "visual": "REVIEW", "factual": "REVIEW", "rights": "REVIEW",
              "editorial": "REVIEW"}
    audio_meter = None
    if status == "PASS":
        from core.audio_quality import inspect_audio
        try:
            audio_meter = inspect_audio(video, target_lufs=-16.0 if content_type == "documentary" else -14.0)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            audio_meter = {"status": "ERROR", "issues": ["Audio metering failed: " + type(exc).__name__]}
        if audio_meter.get("status") not in {"PASS", "REVIEW"}:
            checks["audio"] = "FAIL"
    # Reuse the established visual consistency sampler for severe exposure
    # defects. Absence of a measurable defect does NOT certify semantics,
    # readability, authenticity, originality or visual scene continuity.
    visual_screening = {"status": "REVIEW",
                        "sampling": "three representative frames",
                        "limitations": "Not semantic relevance or full-scene QA"}
    if status == "PASS":
        from core.visual_consistency import media_picture_problem
        try:
            defect = media_picture_problem(video, window_seconds=None,
                                           dark_margin=0.0, check_size=False)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            defect = "Visual sampling failed: " + type(exc).__name__
        if defect:
            checks["visual"] = "FAIL"
            visual_screening["status"] = "FAIL"
            visual_screening["defect"] = str(defect)[:350]
    # Absence of subtitles cannot be silently promoted to caption PASS.
    caption_result = {"status": "REVIEW", "issues": ["No caption file supplied"], "cues": 0}
    if captions is not None:
        if status == "PASS":
            duration = contract.probe_video(video)["duration_seconds"]
            caption_result = check_captions(captions, duration)
        else:
            caption_result = {"status": "FAIL", "issues": ["Media failed technical gate"], "cues": 0}
        checks["captions"] = caption_result["status"]
        # Valid SRT timestamps do not establish speech-to-word alignment.
        # The existing Studio captions adapter explicitly estimates from
        # transcript length, and must remain REVIEW even with perfect syntax.
        if caption_result["status"] == "PASS":
            checks["captions"] = "REVIEW"
            caption_result["timing_alignment"] = "UNVERIFIED"
            caption_result["alignment_evidence"] = "SRT structure only; listen and align against the final recording"
    issues = list(failures)
    if checks["captions"] == "FAIL":
        issues.extend(caption_result["issues"])
    if checks["audio"] == "FAIL":
        issues.extend(str(x)[:300] for x in (audio_meter or {}).get("issues", ["Audio metering failed"]))
    if checks["visual"] == "FAIL":
        issues.append(visual_screening["defect"])
    result = {
        "schema_version": 1, "media": video.name,
        "video_sha256": _hash(video) if video.is_file() else None,
        "content_type": content_type,
        "checks": checks,
        "technical_details": details[:25],
        "captions": caption_result,
        "audio_meter": audio_meter,
        "visual_screening": visual_screening,
        "issues": issues[:30],
        "status": "FAIL" if any(v == "FAIL" for v in checks.values()) else "REVIEW_REQUIRED",
        "release_eligible": False,
        "unverified": ["human factual and scientific review", "visual relevance and continuity",
                       "voice authenticity, pronunciation and audio mix",
                       "source licensing and synthetic-media disclosure",
                       "human editorial confirmation"],
    }
    if report_file is not None:
        contract.write_json(report_file, result)
    return result
