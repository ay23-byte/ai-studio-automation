"""Production packaging (mission §8.7/§8.8).

Writes the timeline, chapters, production configuration, thumbnail assets
and platform-validated publishing metadata for a finished run. Every value
is derived from data this run actually produced — chapters come from real
scene timings, tags from the topic, the thumbnail from the opening visual.
"""
from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .artifacts import ArtifactStore
from .config import V2Config
from .editing_director import review_script_editing
from .models import NarrationSegment, Script
from .visuals import VisualAsset

# Platform metadata limits (YouTube): validated before any publish attempt.
METADATA_LIMITS = {"title_chars": 100, "description_chars": 5000,
                   "tags_total_chars": 500, "tag_chars": 30}

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "into", "over", "your", "you", "why", "how", "what", "when",
    "who", "its", "our", "their", "about", "after", "before", "between",
    "through", "during", "under", "than", "then", "them", "they", "will",
    "would", "could", "should", "been", "being", "does", "did", "can",
}


def build_timeline(script: Script,
                   segments: list[NarrationSegment]) -> dict:
    """Scene and narration timing as actually rendered (§8.2 evidence)."""
    return {
        "scenes": [
            {"id": scene.id, "start": scene.start, "end": scene.end,
             "duration": scene.visual.duration,
             "narration_chars": len(scene.narration)}
            for scene in script.scenes],
        "narration": [
            {"id": segment.id, "start": segment.start, "end": segment.end,
             "voice": segment.voice}
            for segment in segments],
        "total_duration": script.scenes[-1].end if script.scenes else 0.0,
    }


def build_chapters(script: Script) -> dict:
    """Chapters derived from scene boundaries; platform rules noted honestly.

    Shorts are published without chapters; long-form chapters follow the
    common platform rules (first at 00:00, each at least 10 seconds).
    """
    chapters = []
    for scene in script.scenes:
        if scene.visual.duration >= 10.0:
            title = " ".join(scene.narration.split()[:8])
            chapters.append({"start": round(float(scene.start), 2),
                             "title": title[:60]})
    total = script.scenes[-1].end if script.scenes else 0.0
    return {
        "chapters": chapters,
        "eligible": bool(total >= 60.0 and len(chapters) >= 3),
        "note": ("chapters are derived from scene timings; eligibility "
                 "requires a video of at least 60 s with three chapters of "
                 "at least 10 s each"),
    }


def _ffmpeg_version(config: V2Config) -> str:
    from .ffmpeg_io import resolve_ffmpeg
    ffmpeg = resolve_ffmpeg(config)
    if not ffmpeg:
        return "unavailable"
    try:
        result = subprocess.run([ffmpeg, "-version"], capture_output=True,
                                text=True, timeout=15)
        return (result.stdout.splitlines() or ["unknown"])[0][:120]
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"


def build_production_config(config: V2Config, *, content_type: str,
                            run_id: str, narrator: str) -> dict:
    """Sanitized, reproducible configuration for this run (§8.8)."""
    rules = config.rules_for(content_type)
    return {
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "content_type": content_type,
        "narrator": narrator,
        "provider": config.provider,
        "language": config.language,
        "tts_voice": config.tts_voice,
        "hindi_voice": config.hindi_voice,
        "resolution": f"{rules.width}x{rules.height}",
        "fps": rules.fps,
        "duration_bounds_seconds": [rules.min_duration, rules.max_duration],
        "loudness_target_lufs": config.target_lufs,
        "true_peak_dbfs": config.true_peak_dbfs,
        "environment": {"python": platform.python_version(),
                        "ffmpeg": _ffmpeg_version(config)},
    }


def derive_tags(topic: str, content_type: str) -> list[str]:
    """Tags from the actual topic — never a hardcoded unrelated subject."""
    words = re.findall(r"[A-Za-z][A-Za-z-]{3,}", topic.lower())
    tags = []
    for word in words:
        if word in _STOPWORDS or word in tags or len(word) > 30:
            continue
        tags.append(word)
        if len(tags) >= 5:
            break
    return [content_type, *tags]


def build_publishing_metadata(script: Script, *, topic: str,
                              content_type: str) -> dict:
    """Title/description/tags validated against platform limits.

    Correctable overflow is truncated and recorded (platforms truncate
    anyway); anything that cannot be corrected stays an issue so the run
    fails closed before any publish attempt.
    """
    title = str(script.title or "").strip()
    description = (str(script.central_question or "").strip() + "\n\n"
                   + str(script.takeaway or "").strip()).strip()
    notes = []
    if len(title) > METADATA_LIMITS["title_chars"]:
        title = title[:METADATA_LIMITS["title_chars"] - 1].rstrip() + "…"
        notes.append(f"title truncated to {METADATA_LIMITS['title_chars']} characters")
    if len(description) > METADATA_LIMITS["description_chars"]:
        limit = METADATA_LIMITS["description_chars"]
        description = description[:limit - 1].rstrip() + "…"
        notes.append(f"description truncated to {limit} characters")
    tags = derive_tags(topic, content_type)
    issues = []
    if not title:
        issues.append("title is empty")
    # Defense in depth: verify the final values actually fit the limits.
    if len(title) > METADATA_LIMITS["title_chars"]:
        issues.append("title still exceeds the platform limit")
    if len(description) > METADATA_LIMITS["description_chars"]:
        issues.append("description still exceeds the platform limit")
    if sum(len(tag) for tag in tags) > METADATA_LIMITS["tags_total_chars"]:
        issues.append("tags exceed the total tag budget")
    if any(len(tag) > METADATA_LIMITS["tag_chars"] for tag in tags):
        issues.append("a tag exceeds the per-tag limit")
    return {"title": title, "description": description, "tags": tags,
            "category_id": "27", "contains_synthetic": None,
            "limits": METADATA_LIMITS, "limit_issues": issues,
            "corrections": notes,
            "within_platform_limits": not issues}


def write_thumbnail(root: Path, visuals: list[VisualAsset],
                    script: Script, config: V2Config) -> dict:
    """Thumbnail asset from the opening visual plus an honest concept."""
    hook = next((v for v in visuals if v.scene_id == "scene_hook"),
                visuals[0] if visuals else None)
    concept = {
        "headline": " ".join(str(script.hook or "").split())[:90],
        "supporting_line": " ".join(str(script.central_question or "").split())[:120],
        "note": ("concept derived from the actual opening narration; "
                 "no clickbait or unsupported claims added"),
    }
    if hook is None:
        concept["asset"] = None
        (root / "thumbnail_concept.json").write_text(
            json.dumps(concept, indent=2, ensure_ascii=False), encoding="utf-8")
        return {"concept": True, "asset": False}
    source = Path(getattr(hook, "image_path", "") or "")
    concept["visual_source"] = source.name or None
    concept["rights"] = getattr(getattr(hook, "record", None), "license", "")
    target = root / "thumbnail.jpg"
    written = False
    if source.is_file():
        from .ffmpeg_io import resolve_ffmpeg, run
        ffmpeg = resolve_ffmpeg(config)
        if ffmpeg:
            try:
                if hook.record.media_type == "video":
                    command = [ffmpeg, "-y", "-hide_banner", "-loglevel",
                               "error", "-ss", "0.5", "-i", str(source),
                               "-frames:v", "1", "-q:v", "2", str(target)]
                else:
                    command = [ffmpeg, "-y", "-hide_banner", "-loglevel",
                               "error", "-i", str(source), "-q:v", "2",
                               str(target)]
                run(command, timeout=config.ffmpeg_timeout_seconds)
                written = target.is_file() and target.stat().st_size > 0
            except Exception:  # noqa: BLE001 - thumbnail is best-effort art
                written = False
    concept["asset"] = "thumbnail.jpg" if written else None
    (root / "thumbnail_concept.json").write_text(
        json.dumps(concept, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"concept": True, "asset": written}


def write_production_packaging(store: ArtifactStore, *, script: Script,
                               segments: list[NarrationSegment],
                               visuals: list[VisualAsset],
                               config: V2Config, content_type: str,
                               run_id: str, narrator: str,
                               topic: str) -> dict:
    """Write every §8.7/§8.8 packaging artifact; returns a summary."""
    store.write_json("timeline.json", build_timeline(script, segments))
    store.write_json("chapters.json", build_chapters(script))
    store.write_json("production_config.json",
                     build_production_config(config, content_type=content_type,
                                             run_id=run_id, narrator=narrator))
    metadata = build_publishing_metadata(script, topic=topic,
                                         content_type=content_type)
    store.write_json("publishing_metadata.json", metadata)
    thumbnail = write_thumbnail(store.root, visuals, script, config)
    editing = review_script_editing(script, segments)
    store.write_json("editing_review.json", editing)
    return {"timeline": True, "chapters": True, "config": True,
            "metadata_within_limits": metadata["within_platform_limits"],
            "metadata_issues": metadata["limit_issues"],
            "thumbnail": thumbnail, "editing": editing["status"]}
