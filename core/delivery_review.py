"""Read-only diagnostics for the final encode. Never grants release approval."""
import hashlib
import json
import math
from pathlib import Path
import subprocess

from core.ffmpeg_utils import ffmpeg_bin, ffprobe_bin


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _frames(raw, step):
    # Compare two-second sequences, avoiding isolated fades and black frames.
    width = 32 * 18
    if not raw or len(raw) % width:
        raise ValueError("Incomplete frame data")
    previous = None
    seen, repeats = {}, []
    for i in range(0, len(raw), width):
        frame = raw[i:i + width]
        fingerprint = bytes(x // 16 for x in frame) if max(frame) - min(frame) >= 24 else None
        if previous and fingerprint:
            pair = (previous, fingerprint)
            start = (i // width - 1) * step
            first = seen.setdefault(pair, start)
            if start - first >= 5 and len(repeats) < 12:
                repeats.append([first, start])
        previous = fingerprint
    return {"samples": len(raw) // width, "interval_seconds": step, "repeat_pairs_seconds": repeats}


def inspect_video(video, pipeline):
    stream_info = subprocess.run(
        [ffprobe_bin(), "-v", "error", "-show_streams", "-of", "json", str(video)],
        check=True, capture_output=True, timeout=30)
    streams = json.loads(stream_info.stdout)["streams"]
    video_track, audio = [next(s for s in streams if s["codec_type"] == kind)
                          for kind in ("video", "audio")]
    starts = [float(s["start_time"]) for s in (video_track, audio)]
    lengths = [float(s["duration"]) for s in (video_track, audio)]
    if not all(map(math.isfinite, starts + lengths)) or min(lengths) <= 0:
        raise ValueError("Invalid stream timing")
    ends = [start + length for start, length in zip(starts, lengths)]
    start_gap, end_gap = abs(starts[0] - starts[1]), abs(ends[0] - ends[1])
    w, h = video_track["width"], video_track["height"]
    num, den = map(int, video_track["avg_frame_rate"].split("/"))
    fps = num / den
    flags = []
    if max(start_gap, end_gap) > .100001:
        flags.append("stream_boundary_gap")
    if min(w, h) < 1080 or max(w, h) < 1920 or (w > h) != (pipeline == "longform"):
        flags.append("resolution_or_orientation")
    if abs(fps - 30) > .05:
        flags.append("frame_rate")
    step = max(1, math.ceil(lengths[0] / 1800))
    raw = subprocess.run([ffmpeg_bin(), "-nostdin", "-v", "error", "-xerror", "-i", str(video),
                          "-map", "0:v:0", "-vf", f"fps=1/{step},scale=32:18:flags=area,format=gray",
                          "-frames:v", "1801", "-f", "rawvideo", "-"],
                         check=True, capture_output=True, timeout=180).stdout
    sample = _frames(raw, step)
    if abs(sample["samples"] * step - lengths[0]) > step:
        flags.append("incomplete_sample")
    if sample["repeat_pairs_seconds"]:
        flags.append("repeated_visuals")
    with video.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return dict(sample, video_sha256=digest, width=w, height=h, fps=round(fps, 3),
                start_gap_ms=round(start_gap * 1000, 2), end_gap_ms=round(end_gap * 1000, 2),
                duration_seconds=lengths[0], flags=flags, status="REVIEW" if flags else "SAMPLED")


def _continuity(script):
    seen, duplicates = {}, []
    units = script.get("sections") or script.get("scenes") or []
    for number, unit in enumerate(units, 1):
        if not isinstance(unit, dict):
            continue
        text = " ".join(str(unit.get("narration") or unit.get("say") or "").casefold().split())
        if len(text.split()) >= 6 and text in seen:
            duplicates.append([seen[text], number])
        seen.setdefault(text, number)
    return duplicates[:12]


def _thumbnails(build):
    from PIL import Image, ImageStat
    rows = []
    for style in ("bold", "minimal", "cinematic"):
        path = build / "thumbnails" / f"thumbnail_{style}.jpg"
        if path.is_file():
            try:
                with Image.open(path) as image:
                    preview = image.convert("L").resize((160, 90))
                    contrast = round(ImageStat.Stat(preview).stddev[0], 1)
                    rows.append({"style": style, "preview_luma_stddev": contrast,
                                 "width": image.width, "height": image.height})
            except OSError:
                rows.append({"style": style, "error": "unreadable"})
    return rows


def review(build, video, script, report):
    actions = []
    result = {"human_review_required": True, "actions": actions}
    gates = list(build.rglob("narration-qa-*/gate.json"))
    if gates:
        gate = _read(max(gates, key=lambda p: p.stat().st_mtime_ns))
        indices = [i for i in gate.get("unresolved_phrase_indices", []) if type(i) is int]
        result["latest_narration_attempt"] = {"unresolved": indices[:30],
                                               "uninspected": gate.get("uninspected_phrase_count")}
        if indices:
            actions.append(f"Check pronunciation and regenerate phrase indices {indices[:12]} before mastering.")
        elif gate.get("speaker_status") not in (None, "MATCH"):
            actions.append("Check narrator identity against the reference before remastering.")
        elif gate.get("mastering_status") not in (None, "TECHNICAL_PASS"):
            actions.append("Review mastering and measure narration timing again.")
    providers = _read(build / "provider_report.json").get("providers") or []
    limits = sum(int((p.get("http_status_counts") or {}).get("429", 0)) for p in providers)
    result["provider_rate_limits"] = limits if providers else None
    if limits:
        actions.append("Respect provider retry windows and check licensed fallback coverage.")
    result["repeated_script_units"] = _continuity(script)
    if result["repeated_script_units"]:
        actions.append("Review repeated chapter or scene narration before recording again.")
    if report["pipeline"] == "news_short" and (report["research"].get("source_count") or 0) < 2:
        actions.append("Confirm the story with a second independent source before release.")
    if video and video.is_file():
        try:
            result["video"] = inspect_video(video, report["pipeline"])
        except (OSError, ValueError, KeyError, TypeError, StopIteration, ArithmeticError,
                subprocess.SubprocessError):
            result["video"] = {"status": "UNAVAILABLE"}
            actions.append("Inspect stream metadata and decode the final video before approval.")
        flags = result["video"].get("flags", [])
        if "repeated_visuals" in flags:
            actions.append("Review repeated frame sequences at the timestamp pairs and replace unintended reuse.")
        if "stream_boundary_gap" in flags:
            actions.append("Check audio and video start and end offsets before remuxing.")
        if set(flags) & {"resolution_or_orientation", "frame_rate", "incomplete_sample"}:
            actions.append("Check the export preset and verify the complete encode.")
    result["thumbnail_previews"] = _thumbnails(build)
    return result


def screen_short(video, build, scenes, starts, lengths):
    """Reuse the news frame reviewer with measured general Shorts timings."""
    from core.news_semantic_qa import run_semantic_qa
    if not scenes or len(scenes) != len(starts) or len(scenes) != len(lengths):
        raise ValueError("Missing visual review timing")
    shots = [{"shot_id": f"scene_{index}", "start_seconds": start,
              "duration_seconds": duration, "narration": scene.get("say", ""),
              "visual_prompt": scene.get("image") or scene.get("visual_prompt") or "",
              "visual_type": scene.get("visual_type", "unknown")}
             for index, (scene, start, duration) in enumerate(zip(scenes, starts, lengths), 1)]
    target = build / "final_frame_review"
    target.mkdir(parents=True, exist_ok=True)
    manifest = target / "manifest.json"
    manifest.write_text(json.dumps({"shots": shots}, ensure_ascii=False), encoding="utf-8")
    result = run_semantic_qa(video, manifest, target)
    if result.get("status") != "PASS":
        raise ValueError("Final frame-to-narration review incomplete or mismatched. Inspect final_frame_review.")
