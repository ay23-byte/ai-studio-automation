"""Local identity checks for reviewed-news render inputs and narration.

These records bind files and synthesis metadata across rendering and packaging.
They do not authenticate a malicious writer of both the files and the records,
recognise spoken words, establish rights, or replace full human review.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from core.review_contract import sha256_file
from core.visual_integrity import verify_visual

_HASH = re.compile(r"[0-9a-f]{64}")
NEWS_FPS = 30
NEWS_SCENE_GAP = 0.25
NEWS_TAIL = 0.6
NEWS_TIMELINE_VERSION = 1


def visual_frame_spans(durations):
    """Quantise cumulative scene boundaries, including pauses and the final tail.

    Rounding cumulative boundaries rather than each scene independently keeps
    every cut within half a video frame of the corresponding narration start.
    """
    if not durations:
        raise ValueError("News visual timeline has no durations.")
    cursor, start, spans = 0.0, 0, []
    for index, value in enumerate(durations):
        try:
            duration = round(float(value), 6)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("News visual durations must be finite and positive.") from exc
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("News visual durations must be finite and positive.")
        cursor += duration + (NEWS_SCENE_GAP if index < len(durations) - 1 else NEWS_TAIL)
        end = math.floor(cursor * NEWS_FPS + 0.5)
        if end <= start:
            raise ValueError("A news visual scene is shorter than one frame.")
        spans.append((start, end - start))
        start = end
    return spans


def _regular_file(path, label):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"{label} must not be a symbolic link.")
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError(f"{label} is missing or empty: {path}")
    return path


def scene_narration_identity(audio_path, report_path, text, *, label="Scene narration"):
    """Read the synthesis report and verify it describes this audio and text."""
    audio = _regular_file(audio_path, f"{label} audio")
    report_path = _regular_file(report_path, f"{label} synthesis report")
    raw = report_path.read_bytes()
    try:
        report = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"{label} synthesis report is invalid.") from exc
    if not isinstance(report, dict):
        raise ValueError(f"{label} synthesis report is not an object.")
    text_hash = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
    audio_hash = sha256_file(audio)
    screen = report.get("signal_screen")
    try:
        positive = (screen.get("minimum_phrase_non_silent_seconds"), screen.get("assembled_non_silent_seconds"),
                    report.get("assembled_duration_seconds")) if isinstance(screen, dict) else ()
        complete_screen = (isinstance(screen, dict) and screen.get("version") == 1
                           and type(screen.get("phrase_count")) is int and screen["phrase_count"] > 0
                           and len(positive) == 3 and all(type(value) in (int, float)
                               and math.isfinite(value) and value > 0 for value in positive))
    except (ValueError, TypeError, OverflowError):
        complete_screen = False
    if (not complete_screen or report.get("audio_sha256") != audio_hash or report.get("text_sha256") != text_hash):
        raise ValueError(f"{label} synthesis evidence does not match its audio or text; rebuild it.")
    return {"audio_sha256": audio_hash, "report_sha256": hashlib.sha256(raw).hexdigest(),
            "text_sha256": text_hash}, report


def verify_scene_narration(audio_path, report_path, text, evidence, *, label="Scene narration"):
    actual, report = scene_narration_identity(audio_path, report_path, text, label=label)
    if (not isinstance(evidence, dict) or any(not isinstance(evidence.get(key), str)
            or not _HASH.fullmatch(evidence[key]) for key in actual)
            or any(evidence[key] != value for key, value in actual.items())):
        raise ValueError(f"{label} changed or lacks a verified render record; rebuild it.")
    return report


def verify_news_narrations(scenes, manifest, render_dir):
    """Verify the actual per-scene reports/audio used to construct the mix."""
    records = manifest.get("narration_scenes") if isinstance(manifest, dict) else None
    if not isinstance(records, list) or len(records) != len(scenes) or not records:
        raise ValueError("News render lacks a complete per-scene narration record; rebuild it.")
    reports = []
    for index, (scene, record) in enumerate(zip(scenes, records), 1):
        if not isinstance(scene, dict) or not isinstance(record, dict) or type(record.get("scene")) is not int \
                or record["scene"] != index:
            raise ValueError(f"News scene {index} has an invalid narration record.")
        folder = Path(render_dir) / "build" / f"voice_{index - 1:02d}"
        reports.append(verify_scene_narration(folder / "voice.wav", folder / "narration_synthesis_report.json",
                                               scene.get("say"), record, label=f"Scene {index} narration"))
    return reports


def verify_news_visuals(scenes, visual_report):
    """Verify an ordered, asset-backed timeline and its recorded sidecars."""
    segments = visual_report.get("segments") if isinstance(visual_report, dict) else None
    if (not isinstance(segments, list) or not segments or len(segments) != len(scenes)
            or visual_report.get("renderer") != "ffmpeg_media_asset_timeline"
            or type(visual_report.get("actual_assets_rendered")) is not int
            or visual_report["actual_assets_rendered"] != len(scenes)):
        raise ValueError("News render lacks a complete asset-backed visual timeline; rebuild it.")
    if (visual_report.get("timeline_version") != NEWS_TIMELINE_VERSION
            or visual_report.get("frames_per_second") != NEWS_FPS
            or not all(isinstance(segment, dict) for segment in segments)):
        raise ValueError("News render lacks verified visual timing; rebuild it.")
    spans = visual_frame_spans([segment.get("duration_seconds") for segment in segments])
    if visual_report.get("total_frames") != sum(count for _, count in spans):
        raise ValueError("News visual timeline has inconsistent total frame count; rebuild it.")
    paths = []
    for index, (scene, segment, (start, count)) in enumerate(zip(scenes, segments, spans), 1):
        if (type(segment.get("start_frame")) is not int or type(segment.get("frame_count")) is not int
                or segment["start_frame"] != start or segment["frame_count"] != count):
            raise ValueError(f"News scene {index} visual timing does not match the narration timeline.")
        if (not isinstance(scene, dict) or not isinstance(segment, dict)
                or type(segment.get("shot")) is not int or segment["shot"] != index
                or segment.get("renderer") != "ffmpeg_media_asset"
                or scene.get("asset_type") not in {"image", "video"}
                or segment.get("asset_type") != scene.get("asset_type")):
            raise ValueError(f"News scene {index} does not match its rendered visual segment.")
        raw = str(scene.get("asset_path") or "").strip()
        recorded = str(segment.get("asset_path") or "").strip()
        if not raw or not recorded:
            raise ValueError(f"News scene {index} has no recorded source path.")
        asset = Path(raw).expanduser()
        if asset.resolve() != Path(recorded).expanduser().resolve():
            raise ValueError(f"News scene {index} source path differs from the rendered source.")
        verify_visual(asset, {"media_sha256": segment.get("source_sha256"),
                              "sidecar_sha256": segment.get("sidecar_sha256")},
                      label=f"News scene {index}", require_sidecar=True)
        paths.append(asset)
    return paths


def verify_news_render_outputs(manifest, render_dir):
    """Check the final MP4, captions and narration mix recorded by the renderer."""
    paths = {"video_sha256": Path(render_dir) / "review_short.mp4",
             "captions_sha256": Path(render_dir) / "captions.ass",
             "voice_mix_sha256": Path(render_dir) / "voice.wav",
             "licence_sha256": Path(render_dir) / "licenses.csv",
             "credits_sha256": Path(render_dir) / "credits.txt"}
    if not isinstance(manifest, dict):
        raise ValueError("News render manifest is invalid.")
    for key, path in paths.items():
        digest = manifest.get(key)
        if not isinstance(digest, str) or not _HASH.fullmatch(digest):
            raise ValueError(f"News render lacks {key}; rebuild it.")
        _regular_file(path, key.replace("_sha256", ""))
        if sha256_file(path) != digest:
            raise ValueError(f"News render {key} changed after rendering.")
    return {key: manifest[key] for key in paths}
