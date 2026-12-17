"""Final documentary edit/finishing checks bound to the rendered MP4.

This stage verifies delivery metadata, narration-picture duration reconciliation,
EDL continuity and English subtitle sidecars. It deliberately does not claim that
automated checks can judge visual storytelling, subtitle translation quality or
human-perceived audio/video sync.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

from core.ffmpeg_utils import ffprobe_bin


_SRT_BLOCK = re.compile(
    r"(?m)^\s*\d+\s*\n"
    r"(\d{2}:\d{2}:\d{2},\d{3})\s+-->\s+"
    r"(\d{2}:\d{2}:\d{2},\d{3})\s*\n"
    r"(.*?)(?=\n\s*\n|\Z)",
    re.S,
)


def _seconds(clock: str) -> float:
    hours, minutes, rest = clock.split(":")
    seconds, millis = rest.split(",")
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def _probe(path: Path, ffprobe: str | None = None) -> dict[str, Any]:
    command = [
        ffprobe or ffprobe_bin(), "-v", "error", "-show_streams",
        "-show_format", "-of", "json", str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=True)
    value = json.loads(result.stdout)
    if not isinstance(value, dict):
        raise ValueError("FFprobe returned a non-object response")
    return value


def _rate(value: str) -> float:
    try:
        numerator, denominator = str(value).split("/", 1)
        return float(numerator) / float(denominator)
    except (ValueError, ZeroDivisionError, AttributeError):
        return 0.0


def audit_finished_documentary(
    video_path: str | Path,
    build_dir: str | Path,
    expected_seconds: float,
    *,
    ffprobe: str | None = None,
) -> dict[str, Any]:
    """Audit final MP4, EDL continuity, narration duration and English captions."""
    video = Path(video_path)
    root = Path(build_dir)
    issues: list[str] = []
    warnings: list[str] = []
    metrics: dict[str, Any] = {}

    if not video.is_file() or video.stat().st_size <= 0:
        issues.append("Final documentary MP4 is missing or empty")
        probe: dict[str, Any] = {}
    else:
        try:
            probe = _probe(video, ffprobe=ffprobe)
        except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            probe = {}
            issues.append(f"FFprobe could not inspect final MP4: {type(exc).__name__}: {exc}")

    streams = probe.get("streams") or []
    video_streams = [row for row in streams if row.get("codec_type") == "video"]
    audio_streams = [row for row in streams if row.get("codec_type") == "audio"]
    if not video_streams:
        issues.append("Final MP4 has no video stream")
    if not audio_streams:
        issues.append("Final MP4 has no narration/audio stream")

    if video_streams:
        stream = video_streams[0]
        width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
        fps = _rate(stream.get("avg_frame_rate") or stream.get("r_frame_rate"))
        metrics.update({"width": width, "height": height, "fps": round(fps, 3),
                        "video_codec": stream.get("codec_name")})
        if (width, height) != (1920, 1080):
            issues.append(f"Delivery resolution is {width}x{height}; expected 1920x1080")
        if not 29.5 <= fps <= 30.5:
            issues.append(f"Delivery frame rate is {fps:.3f} fps; expected 30 fps")
        if stream.get("codec_name") != "h264":
            issues.append(f"Delivery video codec is {stream.get('codec_name') or 'unknown'}; expected H.264")

    if audio_streams:
        stream = audio_streams[0]
        metrics["audio_codec"] = stream.get("codec_name")
        if stream.get("codec_name") != "aac":
            issues.append(f"Delivery audio codec is {stream.get('codec_name') or 'unknown'}; expected AAC")

    try:
        container_duration = float((probe.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        container_duration = 0.0
    try:
        video_duration = float(video_streams[0].get("duration") or container_duration) if video_streams else 0.0
        audio_duration = float(audio_streams[0].get("duration") or container_duration) if audio_streams else 0.0
    except (TypeError, ValueError):
        video_duration = audio_duration = 0.0
    metrics.update({
        "container_duration_seconds": round(container_duration, 3),
        "video_duration_seconds": round(video_duration, 3),
        "audio_duration_seconds": round(audio_duration, 3),
        "expected_narration_seconds": round(float(expected_seconds), 3),
    })
    if container_duration <= 0:
        issues.append("Final MP4 duration is missing or invalid")
    if video_duration > 0 and audio_duration > 0:
        av_delta = abs(video_duration - audio_duration)
        metrics["audio_video_duration_delta_seconds"] = round(av_delta, 3)
        if av_delta > 0.75:
            issues.append(f"Audio/video stream duration differs by {av_delta:.3f}s (limit 0.75s)")
    if expected_seconds <= 0:
        issues.append("Expected narration duration must be positive")
    elif audio_duration > 0:
        expected = float(expected_seconds)
        narration_delta = abs(audio_duration - expected)
        metrics["narration_duration_delta_seconds"] = round(narration_delta, 3)
        # The appended credits card carries its own (silent/music) audio through
        # the tail, so the audio track legitimately ends with the picture; the
        # picture allowance below already bounds that tail at three minutes.
        # Audio may trail the narration by the same bounded tail, while audio
        # SHORT of the narration still means missing speech (strict 1 second).
        credits_tail = max(0.0, container_duration - expected)
        excess_limit = max(1.0, min(180.0, credits_tail) + 0.75)
        signed_delta = audio_duration - expected
        if signed_delta > excess_limit:
            issues.append(
                f"Audio duration differs from narration timeline by {signed_delta:.3f}s "
                f"(limit {excess_limit:.2f}s)"
            )
        elif signed_delta < -1.0:
            issues.append(
                f"Audio duration differs from narration timeline by {abs(signed_delta):.3f}s "
                f"(limit 1.00s)"
            )
    # Credits may extend the picture after narration, but the programme must not be
    # shorter than its EDL or exceed a conservative 3-minute credits tail.
    if container_duration and expected_seconds > 0:
        if container_duration < float(expected_seconds) - 0.75:
            issues.append("Final picture ends before the narration/EDL programme")
        if container_duration > float(expected_seconds) + 180.0:
            issues.append("Final picture exceeds the narration timeline by more than the 3-minute credits allowance")

    edl_path = root / "edit_decision_list.json"
    if not edl_path.is_file():
        issues.append("Required edit_decision_list.json is missing")
    else:
        try:
            edl = _read_json(edl_path)
            qa = edl.get("qa_report") or {}
            edl_runtime = float(qa.get("runtime_seconds") or 0.0)
            metrics["edl_runtime_seconds"] = round(edl_runtime, 3)
            if qa.get("runtime_within_two_percent") is not True:
                issues.append("EDL runtime reconciliation is not PASS")
            if abs(edl_runtime - float(expected_seconds)) > 0.75:
                issues.append("EDL runtime does not match the narration master timeline")
            if edl.get("missing_asset_requests"):
                issues.append("EDL still contains missing visual asset requests")
            events = edl.get("timeline") or []
            if not events:
                issues.append("EDL has no timeline events")
            previous_end = None
            gaps, overlaps = [], []
            for index, event in enumerate(events, start=1):
                start = float(event.get("start_sec") or 0.0)
                end = float(event.get("end_sec") or 0.0)
                if end <= start:
                    issues.append(f"EDL event {index} has an invalid time range")
                    continue
                if previous_end is not None:
                    delta = start - previous_end
                    if delta > 0.25:
                        gaps.append(round(delta, 3))
                    elif delta < -0.25:
                        overlaps.append(round(abs(delta), 3))
                previous_end = end
            metrics["edl_event_count"] = len(events)
            metrics["edl_gap_count"] = len(gaps)
            metrics["edl_overlap_count"] = len(overlaps)
            if gaps:
                issues.append(f"EDL contains {len(gaps)} timeline gap(s) greater than 0.25s")
            if overlaps:
                issues.append(f"EDL contains {len(overlaps)} unintended overlap(s) greater than 0.25s")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            issues.append(f"EDL could not be validated: {type(exc).__name__}: {exc}")

    srt_path = root / "captions.en.srt"
    vtt_path = root / "captions.en.vtt"
    if not srt_path.is_file() or not vtt_path.is_file():
        issues.append("English subtitle sidecars captions.en.srt and captions.en.vtt are both required")
    else:
        try:
            srt = srt_path.read_text(encoding="utf-8-sig")
            cues = []
            matches = list(_SRT_BLOCK.finditer(srt.strip()))
            for match in matches:
                start, end = _seconds(match.group(1)), _seconds(match.group(2))
                text = re.sub(r"\s+", " ", match.group(3)).strip()
                if not (math.isfinite(start) and math.isfinite(end)):
                    issues.append("English subtitle file contains a non-finite cue timestamp")
                    continue
                if end <= start or not text:
                    issues.append("English subtitle file contains an empty or invalid cue")
                    continue
                cues.append((start, end, text))
            # A cue line the block pattern does not understand (negative or
            # garbled timestamps, broken index) must not vanish silently: the
            # file would then play fewer captions than the narration carries.
            arrow_lines = sum(1 for line in srt.splitlines() if "-->" in line)
            if arrow_lines != len(matches):
                issues.append(
                    f"English subtitle file has {arrow_lines - len(matches)} cue line(s) "
                    "with an unparseable timestamp"
                )
            if not cues:
                issues.append("English subtitle file contains no readable cues")
            previous_end = 0.0
            for index, (start, end, _) in enumerate(cues, start=1):
                if start < previous_end - 0.05:
                    issues.append(f"English subtitle cue {index} overlaps the previous cue")
                    break
                if start > float(expected_seconds) + 1.0:
                    issues.append(f"English subtitle cue {index} starts after narration ends")
                    break
                if end > float(expected_seconds) + 1.0:
                    issues.append(f"English subtitle cue {index} extends beyond narration")
                    break
                previous_end = end
            metrics["english_subtitle_cue_count"] = len(cues)
            metrics["english_subtitle_last_end_seconds"] = round(cues[-1][1], 3) if cues else 0.0
            if cues and cues[0][0] > 2.0:
                warnings.append("First English subtitle appears more than 2 seconds after programme start")
            if cues and cues[-1][1] < float(expected_seconds) - 8.0:
                warnings.append("English subtitle coverage ends more than 8 seconds before narration ends")
            vtt = vtt_path.read_text(encoding="utf-8-sig")
            if not vtt.lstrip().startswith("WEBVTT"):
                issues.append("English VTT sidecar is missing the WEBVTT header")
        except (OSError, UnicodeError, ValueError) as exc:
            issues.append(f"English subtitle sidecars could not be parsed: {type(exc).__name__}: {exc}")

    report = {
        "schema_version": 1,
        "status": "FAIL" if issues else "PASS",
        "video_file": video.name,
        "video_size_bytes": video.stat().st_size if video.is_file() else 0,
        "metrics": metrics,
        "issues": issues,
        "warnings": warnings,
        "human_visual_review_required": True,
        "human_audio_visual_sync_review_required": True,
        "limitations": [
            "FFprobe metadata and duration checks do not prove perceived lip-sync or visual continuity.",
            "Automated checks do not certify black-frame/freeze-frame absence, storytelling quality or subtitle translation accuracy.",
            "A human must inspect representative frames across every chapter and listen to the complete programme.",
        ],
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "documentary_finishing_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report
