"""Render human-approved news Shorts through the existing TTS and FFmpeg renderer.

This stage intentionally stops at a review MP4. It never uploads or publishes.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import subprocess
import tempfile
import textwrap
from pathlib import Path
from typing import Any

from core.asset_licensing import build_licence_register
from core.ffmpeg_utils import PROBE_TIMEOUT, ffmpeg_bin, ffprobe_bin, render_timeout, subtitles_filter, video_encoder_args
from core.news_short_evidence import NEWS_FPS, NEWS_SCENE_GAP, NEWS_TAIL, NEWS_TIMELINE_VERSION, visual_frame_spans

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_MEDIA = {"image", "video"}


def news_audio_master_filter() -> str:
    """Master with AAC headroom and no automatic limiter makeup gain."""
    return "loudnorm=I=-14:TP=-2:LRA=9,alimiter=limit=0.794328:level=0:latency=1"


def validate_render_inputs(script: dict[str, Any], approval: dict[str, Any] | None = None) -> list[dict]:
    if script.get("editorial_status") != "approved_for_production":
        raise ValueError("Script must be explicitly marked approved_for_production after human script/fact review.")
    if not isinstance(approval, dict) or approval.get("status") != "approved":
        raise ValueError("A separate production approval JSON with status='approved' is required.")
    scenes = script.get("scenes")
    if not isinstance(scenes, list) or not 4 <= len(scenes) <= 6:
        raise ValueError("A news Short must contain 4–6 reviewed scenes.")
    known_sources = {str(s.get("source_id")) for s in script.get("sources", []) if s.get("source_id")}
    for index, scene in enumerate(scenes, 1):
        if not str(scene.get("say") or "").strip():
            raise ValueError(f"Scene {index} has no narration.")
        if not str(scene.get("caption") or "").strip():
            raise ValueError(f"Scene {index} has no reviewed caption.")
        refs = scene.get("source_ids", [])
        if not isinstance(refs, list) or not refs or not set(map(str, refs)).issubset(known_sources):
            raise ValueError(f"Scene {index} must cite known source_ids.")
        media_type = scene.get("asset_type")
        if media_type not in ALLOWED_MEDIA:
            raise ValueError(f"Scene {index} asset_type must be image or video.")
        path = Path(str(scene.get("asset_path") or "")).expanduser()
        if path.is_symlink():
            raise ValueError(f"Scene {index} asset must not be a symbolic link.")
        if not path.is_file():
            raise FileNotFoundError(f"Scene {index} asset does not exist: {path}")
        sidecar = path.with_suffix(path.suffix + ".source.json")
        if sidecar.is_symlink():
            raise ValueError(f"Scene {index} provenance must not be a symbolic link.")
        if not sidecar.is_file():
            raise ValueError(f"Scene {index} asset is missing its provenance sidecar: {sidecar}")
        try:
            metadata = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"Scene {index} provenance sidecar is invalid JSON.") from exc
        if not isinstance(metadata, dict) or not metadata.get("provider"):
            raise ValueError(f"Scene {index} sidecar needs a provider.")
        project_graphic = (
            metadata.get("provider") == "LabLens/AI Studio local graphic renderer"
            and metadata.get("asset_type") == "programmatic_graphic"
            and metadata.get("ai_generated") is False
        )
        if project_graphic:
            if not metadata.get("licence") or not metadata.get("font_licence"):
                raise ValueError(f"Scene {index} project graphic needs project and font licence labels.")
            if not metadata.get("font_licence_url") or not metadata.get("attribution_text"):
                raise ValueError(f"Scene {index} project graphic needs font licence URL and attribution.")
        elif not (metadata.get("page_url") or metadata.get("url")):
            raise ValueError(f"Scene {index} sidecar needs page_url/url.")
        if str(metadata.get("asset_type", "")).lower().startswith("ai_generated"):
            if not scene.get("ai_disclosure") or not metadata.get("terms_reviewed"):
                raise ValueError(f"Scene {index} AI asset needs ai_disclosure=true and terms_reviewed=true.")
        else:
            if not metadata.get("licence") and not metadata.get("license"):
                raise ValueError(f"Scene {index} real asset needs an explicit licence label.")
            has_licence_url = metadata.get("licence_url") or metadata.get("license_url")
            if not has_licence_url and not (project_graphic and metadata.get("font_licence_url")):
                raise ValueError(f"Scene {index} real asset needs a licence URL.")
    return scenes


def _ass_time(seconds: float) -> str:
    centis = max(0, round(seconds * 100))
    h, rem = divmod(centis, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _subtitle_text(narration: str, width: int = 42) -> str:
    """Create readable Hindi subtitles from the spoken narration, not English graphic copy."""
    clean = str(narration).replace("\\N", " ").replace("\n", " ")
    clean = clean.replace("{", "").replace("}", "").strip()
    return textwrap.fill(clean, width=width, break_long_words=False, break_on_hyphens=False)


def _write_ass(scenes: list[dict], durations: list[float], output: Path, language: str = 'hindi') -> None:
    rows = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920",
        "ScaledBorderAndShadow: yes", "WrapStyle: 2", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        # Compact, boxed Hindi subtitles sit in the lower safe band instead of over the
        # center of the project graphics. Noto Sans Devanagari is installed in CI.
        ("Style: News,Noto Sans,52,&H00FFFFFF,&H0000D7FF,&H00101010,&H78000000,0,0,0,0,100,100,0,0,3,2,1,2,90,90,300,1" if str(language).lower() in {"english", "hinglish"} else "Style: News,Noto Sans Devanagari,46,&H00FFFFFF,&H0000D7FF,&H00101010,&H78000000,0,0,0,0,100,100,0,0,3,2,1,2,90,90,300,1"),
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
    ]
    cursor = 0.0
    for scene, duration in zip(scenes, durations):
        subtitle = _subtitle_text(scene["say"])
        rows.append(f"Dialogue: 0,{_ass_time(cursor)},{_ass_time(cursor + duration)},News,,0,0,0,,{subtitle}")
        cursor += duration + NEWS_SCENE_GAP
    output.write_text("\n".join(rows) + "\n", encoding="utf-8")


def _assert_video_frames(path: Path, expected: int) -> None:
    """Check the actual MP4 stream, not only the duration requested from FFmpeg."""
    try:
        raw = subprocess.check_output([
            ffprobe_bin(), "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=nb_frames,avg_frame_rate", "-of", "json", str(path),
        ], text=True, timeout=PROBE_TIMEOUT)
        stream = json.loads(raw)["streams"][0]
        frames = int(stream["nb_frames"])
        numerator, denominator = map(int, stream["avg_frame_rate"].split("/"))
        if denominator <= 0 or numerator != NEWS_FPS * denominator or frames != expected:
            raise ValueError("unexpected frame count or frame rate")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError) as exc:
        raise RuntimeError(f"News video {path.name} does not contain the expected {expected} frames at {NEWS_FPS} fps.") from exc


def _moving_news_source(source: Path, workdir: Path, index: int) -> tuple[Path, dict | None]:
    """Keep a contiguous moving window of the approved, black-trimmed asset.

    Freeze intervals are measured using the production gate, not mean-luma
    variation (which can be caused by grain). Never substitute another asset.
    """
    from core.editing_defect_qa import DEFAULT_FREEZE_MIN_SECONDS, freeze_intervals

    freezes = freeze_intervals(source)
    if not freezes:
        return source, None
    probe = subprocess.check_output([
        ffprobe_bin(), "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=duration:format=duration", "-of", "json",
        str(source),
    ], text=True, timeout=PROBE_TIMEOUT)
    info = json.loads(probe)
    stream = (info.get("streams") or [{}])[0]
    duration = float(stream.get("duration") if stream.get("duration") not in (None, "N/A")
                     else (info.get("format") or {}).get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError(f"News scene {index}: cannot measure video duration for freeze repair")
    windows = []
    cursor = 0.0
    for event in freezes:
        start = min(duration, max(cursor, event["start"]))
        if start > cursor:
            windows.append((cursor, start))
        cursor = min(duration, max(start, event["end"] if event["end"] is not None else duration))
    if cursor < duration:
        windows.append((cursor, duration))
    start, end = max(windows, key=lambda pair: pair[1] - pair[0], default=(0.0, 0.0))
    if end - start < DEFAULT_FREEZE_MIN_SECONDS:
        raise RuntimeError(
            f"News scene {index}: approved video has no usable moving window; "
            "replace the asset at the review stage")
    target = workdir / f"news{index:02d}_moving.mp4"
    subprocess.run([
        ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(source),
        "-map", "0:v:0", "-vf", f"trim=start={start:.6f}:end={end:.6f},setpts=PTS-STARTPTS",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
        "-pix_fmt", "yuv420p", str(target),
    ], check=True, timeout=render_timeout())
    if freeze_intervals(target):
        raise RuntimeError(f"News scene {index}: trimmed video still freezes; replace the approved asset")
    return target, {
        "method": "longest_contiguous_moving_window",
        "time_reference": "black_sanitized_source",
        "start_seconds": start, "end_seconds": end, "removed_freeze_intervals": freezes,
    }


def _news_sample_clock(duration):
    return f"aresample=48000,asetpts=N/SR/TB,apad,atrim=duration={duration:.9f}"


def _news_voice_edges(durations):
    """Smooth brief level jumps on the decoded voice, before mixing with music."""
    cursor = 0.0
    edges = []
    for duration in durations:
        if cursor:
            edges.append(cursor)
        cursor += duration
        edges.append(cursor)
        cursor += NEWS_SCENE_GAP
    # Evaluate a raised cosine in 5 ms blocks, preserving the full word
    # duration. Leave the continuous background and interior phrases alone.
    distance = "0.060"
    for edge in edges:
        distance = f"min({distance},abs(t+0.0025-{edge:.6f}))"
    return ("asetnsamples=n=220:p=0,"
            f"volume='0.57-0.43*cos(PI*{distance}/0.060)':eval=frame")


def _news_flash_filter(video, segments):
    """Correct isolated luminance pulses inside shots, before captions are added."""
    from src.visual_content_qa import _luma_series
    levels = _luma_series(video, max_frames=sum(row["frame_count"] for row in segments))
    pulses = []
    dips = []
    for row in segments:
        lo = row["start_frame"]
        hi = min(len(levels), lo + row["frame_count"])
        for i in range(lo+1, hi-1):
            left, value, right = levels[i-1:i+2]
            # Correct a single-frame exposure drop only if both sides agree.
            # The probe is full-range grey, the encoder uses studio-range Y.
            if (min(left, right) - value >= max(7, .20 * value)
                    and abs(left - right) <= max(5, .25 * value)):
                lift = round(((left + right) / 2 - value) * 219 / 255)
                dips.append((i, min(24, lift)))
            for end in range(i+1, min(i+7, hi)):
                base = max(levels[i-1], levels[end])
                threshold = max(16, .25 * base) if end == i + 1 else 38
                if min(levels[i:end]) - base >= threshold:
                    gain = max(.35, base / min(levels[i:end]))
                    pulses.append((i, end - 1, gain))
                    break
    if len(pulses) + len(dips) > 32:
        raise ValueError("News footage has repeated flashes. Replace the source.")
    lift_filter = "".join(
        f"lutyuv=y='min(235,val+{lift})':enable='eq(n,{i})',"
        for i, lift in dips if not any(a-1 <= i <= b+1 for a, b, _ in pulses)
    )
    return lift_filter + "".join(
        f"lutyuv=y='16+(val-16)*{gain:.3f}':enable='between(n,{a},{b})',"
        for a, b, gain in pulses
    )


def _portrait_framing(duration, index):
    """Keep short shots centred and ease longer landscape crops across the scene."""
    if duration <= 4:
        return ("scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
                "crop=1080:1920,setsar=1,fps=30")
    # Overscan bounds the move to 74 x 96 pixels either side of centre.
    # Reset timestamps after loop/trim. Full chroma permits single-pixel moves.
    direction = 1 if index % 2 else -1
    ease = f"sin((min(1,t/{duration:.9f})-0.5)*PI)"
    return ("setpts=PTS-STARTPTS,fps=30,"
            "scale=1242:2208:force_original_aspect_ratio=increase:flags=lanczos,"
            "crop=1242:2208,format=yuv444p,"
            f"crop=1080:1920:x='81+({direction*74})*{ease}':y='144+96*{ease}',"
            "format=yuv420p,setsar=1")


def _render_media_timeline(scenes: list[dict], durations: list[float], output: Path, workdir: Path,
                           identities: list[dict] | None = None) -> dict:
    """Assemble the approved media, checking its bytes before and after encoding."""
    from core.visual_integrity import snapshot_visual, verify_visual
    if not scenes or len(scenes) != len(durations):
        raise ValueError("News visual durations must match the scene count.")
    spans = visual_frame_spans(durations)
    durations = [round(float(value), 6) for value in durations]
    identities = identities if identities is not None else [
        snapshot_visual(Path(str(scene["asset_path"])).expanduser(), require_sidecar=True) for scene in scenes]
    if len(identities) != len(scenes):
        raise ValueError("News visual identities do not match the scene count.")
    segments = []
    report = []
    for index, (scene, duration, identity, (start_frame, frame_count)) in enumerate(
            zip(scenes, durations, identities, spans), start=1):
        # Hold each scene through its following pause; the last also covers the
        # final audio tail. Cumulative frame rounding prevents timing drift.
        visual_duration = frame_count / NEWS_FPS
        source = Path(str(scene["asset_path"])).expanduser()
        verify_visual(source, identity, label=f"News scene {index}", require_sidecar=True)
        kind = scene["asset_type"]
        segment = workdir / f"visual_{index:02d}.mp4"
        common = [
            ffmpeg_bin(), "-y", "-loglevel", "error",
        ]
        motion_repair = None
        if kind == "video":
            # Loop only when a source clip is shorter than the narration beat;
            # no audio from stock footage is carried into the final mix.
            # (§9.2/§9.7) Black leaders/tails are trimmed first so a stock
            # clip cannot put black frames into a news scene.
            from core.source_sanitizer import sanitize_clip
            # The sanitized copy is a render intermediate only: provenance
            # verification and the segment report must stay bound to the
            # original asset (its sidecar lives beside the original, and
            # the identity hashes describe the original bytes).
            render_source = sanitize_clip(source, workdir, name=f"news{index:02d}_clean", grade=0.0)
            render_source, motion_repair = _moving_news_source(render_source, workdir, index)
            args = common + [
                "-stream_loop", "-1", "-i", str(render_source),
                "-t", f"{visual_duration:.9f}",
                "-vf",
                _portrait_framing(visual_duration, index) + ","
                "eq=contrast=1.035:saturation=0.92:brightness=0.005,"
                "vignette=PI/6,noise=alls=3:allf=t",
                "-an", *video_encoder_args(["-c:v", "libx264", "-preset", "veryfast",
                                          "-crf", "18", "-pix_fmt", "yuv420p",
                                          "-r", str(NEWS_FPS)], quality=19, fps=NEWS_FPS),
                "-frames:v", str(frame_count), str(segment),
            ]
        else:
            args = common + [
                "-loop", "1", "-framerate", str(NEWS_FPS), "-i", str(source),
                "-t", f"{visual_duration:.9f}",
                "-vf",
                f"scale=2160:3840:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop=2160:3840,zoompan=z='min(1.22,1+0.22*(1-(1-on/{frame_count})*(1-on/{frame_count})))':"
                f"d=1:x='max(0,iw/2-(iw/zoom/2)-0.015*iw*(1-(1-on/{frame_count})*(1-on/{frame_count})))':"
                f"y='max(0,ih/2-(ih/zoom/2)-0.015*ih*(1-(1-on/{frame_count})*(1-on/{frame_count})))':"
                f"s=1080x1920:fps=30,setsar=1,"
                "eq=contrast=1.035:saturation=0.92:brightness=0.005,"
                "vignette=PI/6,noise=alls=3:allf=t",
                "-an", *video_encoder_args(["-c:v", "libx264", "-preset", "veryfast",
                                          "-crf", "18", "-pix_fmt", "yuv420p",
                                          "-r", str(NEWS_FPS)], quality=19, fps=NEWS_FPS),
                "-frames:v", str(frame_count), str(segment),
            ]
        subprocess.run(args, check=True, timeout=render_timeout())
        verify_visual(source, identity, label=f"News scene {index}", require_sidecar=True)
        _assert_video_frames(segment, frame_count)
        if kind == "video":
            from core.editing_defect_qa import freeze_intervals
            if freeze_intervals(segment):
                raise RuntimeError(
                    f"News scene {index}: portrait render still contains a frozen interval; "
                    "replace the approved video with moving footage")
        segments.append(segment)
        report.append({
            "shot": index, "asset_type": kind, "asset_path": str(source.resolve()),
            "source_sha256": identity["media_sha256"], "sidecar_sha256": identity["sidecar_sha256"],
            "duration_seconds": duration,
            "start_frame": start_frame, "frame_count": frame_count,
            "renderer": "ffmpeg_media_asset",
            "framing": ("still_zoom" if kind != "video" else
                        "eased_pan" if visual_duration > 4 else "centre_crop"),
            **({"motion_repair": motion_repair} if motion_repair else {}),
        })

    concat_list = workdir / "visual_concat.txt"
    concat_list.write_text(
        "".join("file '" + str(p.resolve()).replace("'", "'\\''") + "'\n" for p in segments),
        encoding="utf-8",
    )
    subprocess.run([
        ffmpeg_bin(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
        "-i", str(concat_list), "-an",
        *video_encoder_args(["-c:v", "libx264", "-preset", "veryfast",
                             "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(NEWS_FPS)],
                            quality=19, fps=NEWS_FPS),
        str(output),
    ], check=True, timeout=render_timeout())
    total_frames = sum(count for _, count in spans)
    _assert_video_frames(output, total_frames)
    for index, (scene, identity) in enumerate(zip(scenes, identities), 1):
        verify_visual(Path(str(scene["asset_path"])).expanduser(), identity,
                      label=f"News scene {index}", require_sidecar=True)
    return {
        "renderer": "ffmpeg_media_asset_timeline",
        "timeline_version": NEWS_TIMELINE_VERSION, "frames_per_second": NEWS_FPS,
        "total_frames": total_frames,
        "segments": report,
        "actual_assets_rendered": len(report),
    }


def render_review_copy(script_path: str | Path, approval_path: str | Path,
                       output_dir: str | Path) -> dict:
    from core.news_short_evidence import scene_narration_identity, verify_news_narrations, verify_news_visuals
    from core.review_contract import sha256_file, write_json
    from core.visual_integrity import snapshot_visual, verify_visual

    script_path, approval_path = Path(script_path), Path(approval_path)
    script_bytes = script_path.read_bytes()
    script_hash = hashlib.sha256(script_bytes).hexdigest()
    script = json.loads(script_bytes)
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    scenes = validate_render_inputs(script, approval)
    visual_identities = [snapshot_visual(Path(str(scene["asset_path"])).expanduser(), require_sidecar=True)
                         for scene in scenes]
    # Metadata and licence decisions must describe the same sidecars that will be rendered.
    validate_render_inputs(script, approval)
    for index, (scene, identity) in enumerate(zip(scenes, visual_identities), 1):
        verify_visual(Path(str(scene["asset_path"])).expanduser(), identity,
                      label=f"News scene {index}", require_sidecar=True)
    # Manifest consumers resolve relative paths against the render directory.
    outdir = Path(output_dir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    build_dir = outdir / "build"
    build_dir.mkdir(parents=True, exist_ok=True)
    _pending = {}

    # Mission 02: Daily News is the third pipeline and does not use
    # core.jobs.Checkpoint, so it joins the shared stage contract directly here.
    # Like the Shorts projection, this is observational: a telemetry failure may
    # never break a render, so construction is guarded and every call below is
    # skipped when the ledger is unavailable.
    stage_ledger = None
    try:
        from src.production_v2.stages import StageLedger
        # ``topic``/``language`` are only bound further down this function, so
        # the ledger is seeded from the validated script itself.
        stage_ledger = StageLedger(build_dir, run_id=outdir.name, content_type="news_short")
        stage_ledger.record("input", "done",
                            language=str(script.get("language") or ""),
                            topic=str(script.get("topic") or script.get("title") or ""),
                            scene_count=len(scenes))
        # The script was authored and approved by an earlier workflow step; this
        # function only reaches here once validate_render_inputs() has re-checked
        # that approval against the contract, so the stage is credited as reused
        # with the hash it was verified under -- never as freshly produced.
        stage_ledger.reused("script", approved=True,
                            script_sha256=script_hash[:16],
                            approval_sha256=hashlib.sha256(approval_path.read_bytes()).hexdigest()[:16],
                            scenes=len(scenes))
    except Exception as exc:  # pragma: no cover - observability only
        print(f"WARNING: news stage ledger unavailable: {type(exc).__name__}: {exc}")
        stage_ledger = None

    def _stage(stage, status, **detail):
        if stage_ledger is None:
            return
        try:
            stage_ledger.record(stage, status, **detail)
        except Exception as exc:  # pragma: no cover - observability only
            print(f"WARNING: could not record news stage {stage!r}: {exc}")

    timeline = []
    for index, scene in enumerate(scenes):
        timeline.append({
            "_start": index * 3.0,
            "_media": {"path": scene["asset_path"], "type": scene["asset_type"]},
            "visual_prompt": scene.get("image", ""),
            "on_screen_text": scene.get("label", ""),
            "source_refs": scene.get("source_ids", []),
        })
    licence = build_licence_register(timeline, outdir)
    if licence["blocked_count"]:
        raise ValueError(f"Licence register blocked {licence['blocked_count']} asset(s); replace them before rendering.")
    with Path(licence["csv_path"]).open(newline="", encoding="utf-8-sig") as handle:
        statuses = [row["use_status"] for row in csv.DictReader(handle)]
    if any(status not in {"eligible_pending_human_review", "ai_reconstruction_disclosure_and_terms_review"} for status in statuses):
        raise ValueError("An asset did not pass the conservative licence metadata gate.")
    for index, (scene, identity) in enumerate(zip(scenes, visual_identities), 1):
        verify_visual(Path(str(scene["asset_path"])).expanduser(), identity,
                      label=f"News scene {index}", require_sidecar=True)
    licence_path, credits_path = Path(licence["csv_path"]), Path(licence["credits_path"])
    licence_hash, credits_hash = sha256_file(licence_path), sha256_file(credits_path)
    # Metadata checks do not prove visual relevance or legal rights. Human review remains mandatory.

    from core.voice import synthesise
    # Same verified narration engine as Shorts and long-form (mission: one
    # narration engine in all three pipelines): the production session pins
    # the qualified engine, speaker reference and contextual prosody, and
    # strict QA (independent ASR lexical check, bounded repair, speaker
    # similarity, mastering gates) runs for every scene phrase. The daily
    # news workflows provision the production speech stack
    # (scripts/ci/install_production_speech.sh) required for Indic QA.
    from core.production_speech import (production_session, record_session,
                                        synthesise_checked, verify_report)
    news_language = script.get("language", "hindi")
    news_gender = script.get("voice_gender", "female")
    wavs, durations, narration_scenes = [], [], []
    from core.production_speech import format_settings
    programme = None
    with format_settings("daily_news", news_language), production_session(news_language, news_gender, synthesise):
        session_reference = os.getenv("STUDIO_SPEAKER_REFERENCE_SHA256", "")
        if os.getenv("STUDIO_STRICT_NARRATION_QA") == "1":
            from core.news_programme_voice import render_programme
            programme = render_programme(scenes, build_dir, news_language, news_gender,
                                         synthesise, session_reference)
        for index, scene in enumerate(scenes):
            phrase_dir = build_dir / f"voice_{index:02d}"
            report_path = phrase_dir / "narration_synthesis_report.json"
            if programme is not None:
                wav = phrase_dir / "voice.wav"
            else:
                wav, _ = synthesise_checked(synthesise, scene["say"], phrase_dir,
                                            language=news_language, gender=news_gender)
                if Path(wav).resolve() != (phrase_dir / "voice.wav").resolve():
                    raise ValueError(f"Scene {index + 1} narration returned an unexpected audio path.")
                report = json.loads(report_path.read_text(encoding="utf-8"))
                record_session(report_path, report, news_language, session_reference)
                verify_report(report, news_language, session_reference)
            identity, scene_report = scene_narration_identity(
                wav, report_path, scene["say"],
                label=f"Scene {index + 1} narration")
            narration_scenes.append({"scene": index + 1, **identity})
            wavs.append(wav)
            probe = subprocess.check_output([
                ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(wav)
            ], text=True, timeout=PROBE_TIMEOUT).strip()
            duration = float(probe)
            declared = float(scene_report.get("assembled_duration_seconds") or 0)
            if (not math.isfinite(duration) or not math.isfinite(declared) or duration <= 0
                    or declared <= 0 or abs(duration - declared) > max(0.35, duration * 0.01)):
                raise ValueError(f"Scene {index + 1} narration duration does not match its synthesis report.")
            durations.append(round(duration, 6))
    voice_record = {"narration_scenes": narration_scenes}
    verify_news_narrations(scenes, voice_record, outdir)

    from core.audio_production import (
        create_original_music_bed, fade_after_narration, narration_cleanup_filter, music_profile,
        write_audio_production_report,
    )
    voice_path = outdir / "voice.wav"
    if programme is not None:
        import shutil
        shutil.copyfile(programme, voice_path)
        if sha256_file(voice_path) != scene_report["programme_source"]["audio_sha256"]:
            raise ValueError("Programme audio changed before the news mix")
    else:
        inputs = []
        filters = []
        for index, wav in enumerate(wavs):
            inputs += ["-i", str(wav)]
            filters.append(f"[{index}:a]aresample=44100,aformat=sample_fmts=s16:channel_layouts=mono"
                           + (f",apad=pad_dur={NEWS_SCENE_GAP}" if index < len(wavs)-1 else "")
                           + f"[a{index}]")
        filters.append("".join(f"[a{i}]" for i in range(len(wavs)))
                       + f"concat=n={len(wavs)}:v=0:a=1[out]")
        subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", *inputs,
                        "-filter_complex", ";".join(filters), "-map", "[out]",
                        "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", str(voice_path)],
                       check=True, timeout=render_timeout())
    verify_news_narrations(scenes, voice_record, outdir)
    _stage("narration", "done", scenes=len(wavs), voice_mix_sha256_prefix=sha256_file(voice_path)[:16])
    voice_mix_hash = sha256_file(voice_path)
    total = sum(durations) + NEWS_SCENE_GAP * (len(durations)-1)
    ass_path = outdir / "captions.ass"
    _write_ass(scenes, durations, ass_path, language=script.get('language', 'hindi'))
    captions_hash = sha256_file(ass_path)

    # Render the actual downloaded/approved media assets. Do not substitute
    # generic motion-graphics cards for footage or photographs.
    visual_path = build_dir / "media_visuals.mp4"
    visual_report = _render_media_timeline(scenes, durations, visual_path, build_dir, visual_identities)
    _stage("visual_plan", "done", scenes=len(scenes))
    _stage("assets", "done", **{key: visual_report[key] for key in ("total_frames", "fps")
                                if key in visual_report})
    _stage("timeline", "done", narration_scenes=len(durations))
    final_path = outdir / "review_short.mp4"
    subtitle_filter = _news_flash_filter(visual_path, visual_report["segments"]) + subtitles_filter(ass_path)
    mux_duration = visual_report["total_frames"] / NEWS_FPS
    if abs(mux_duration - (total + NEWS_TAIL)) > 0.5 / NEWS_FPS + 1e-6:
        raise ValueError("News visual timeline does not cover the narration and final tail.")
    topic = str(script.get("topic") or script.get("title") or "daily news")
    profile = music_profile(topic, "news")
    music_source = "caller_supplied"
    music_path = script.get("music_path")
    supplied_music_is_licensed = False
    if music_path and Path(music_path).is_file():
        sidecar = Path(str(music_path) + ".source.json")
        try:
            music_metadata = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else {}
            supplied_music_is_licensed = bool(
                music_metadata.get("licence") or music_metadata.get("license")
            ) and bool(music_metadata.get("licence_url") or music_metadata.get("license_url"))
        except (OSError, ValueError):
            supplied_music_is_licensed = False
    if not music_path or not Path(music_path).is_file() or not supplied_music_is_licensed:
        music_path, profile = create_original_music_bed(
            build_dir / "original_news_music.wav", mux_duration, topic, "news"
        )
        music_source = "original_generated"
    write_audio_production_report(outdir, profile, music_source)
    from core.audio_quality import inspect_narration, assert_narration_screening
    narration_report = inspect_narration(voice_path, outdir)
    assert_narration_screening(narration_report)
    audio_graph = (
        f"[1:a]{narration_cleanup_filter()},aresample=44100,{_news_voice_edges(durations)},"
        f"apad,atrim=duration={mux_duration:.3f}[voice0];[voice0]asplit=2[voice][key];"
        f"[2:a]aresample=44100,volume=0.42,highpass=f=90,lowpass=f=12000,equalizer=f=2700:t=q:w=1:g=-3,"
        f"afade=t=in:st=0:d=1.0[music];"
        "[music][key]sidechaincompress=threshold=0.025:ratio=7:attack=12:release=500:makeup=1[duck];"
        f"[voice][duck]amix=inputs=2:duration=first:normalize=0,"
        # The fade begins after the last narration beat; fading the whole mix
        # earlier would attenuate the end of the presenter's final sentence.
        f"{fade_after_narration(total, mux_duration)},"
        # FFmpeg alimiter defaults to automatic makeup gain, raising the
        # just-mastered peak back toward full scale. Preserve headroom for AAC.
        # Loudnorm flushes its look-ahead in smaller blocks. Some FFmpeg
        # versions leave a timestamp hole before the final blocks. Clock
        # contiguous PCM by sample count before AAC packetisation.
        f"{news_audio_master_filter()},{_news_sample_clock(mux_duration)}[aout]"
    )
    with tempfile.NamedTemporaryFile(prefix=".review-short-candidate-", suffix=".mp4",
                                     dir=outdir, delete=False) as handle:
        candidate = Path(handle.name)
    try:
        subprocess.run([
            ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(visual_path),
            "-i", str(voice_path), "-stream_loop", "-1", "-t", f"{mux_duration:.3f}",
            "-i", str(music_path), "-vf", subtitle_filter,
            "-filter_complex", audio_graph,
            "-map", "0:v:0", "-map", "[aout]",
            "-t", f"{mux_duration:.9f}", "-frames:v", str(visual_report["total_frames"]),
            *video_encoder_args(["-c:v", "libx264", "-preset", "fast",
                                 "-crf", "19", "-pix_fmt", "yuv420p"], quality=20, fps=NEWS_FPS),
            "-c:a", "aac", "-b:a", "192k",
            "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(candidate)
        ], check=True, timeout=render_timeout())
        if not candidate.is_file() or candidate.stat().st_size == 0:
            raise RuntimeError("The news renderer did not produce a complete review MP4.")
        _assert_video_frames(candidate, visual_report["total_frames"])
        verify_news_visuals(scenes, visual_report)
        verify_news_narrations(scenes, voice_record, outdir)
        if (sha256_file(script_path) != script_hash or sha256_file(ass_path) != captions_hash
                or sha256_file(voice_path) != voice_mix_hash or sha256_file(licence_path) != licence_hash
                or sha256_file(credits_path) != credits_hash):
            raise ValueError("News script, captions, narration mix or rights evidence changed during rendering.")
        os.replace(candidate, final_path)
    finally:
        candidate.unlink(missing_ok=True)
    shot_manifest = []
    shot_cursor = 0.0
    for index, (scene, duration) in enumerate(zip(scenes, durations), start=1):
        shot_manifest.append({
            "shot_id": f"shot_{index:02d}",
            "start_seconds": round(shot_cursor, 3),
            "duration_seconds": round(duration, 3),
            "narration": str(scene.get("say", "")),
            "visual_prompt": str(scene.get("image") or scene.get("visual_prompt") or ""),
            "visual_type": str(scene.get("asset_type") or "unknown"),
            "caption": str(scene.get("caption", "")),
            "source_ids": scene.get("source_ids", []),
            "ai_disclosure": scene.get("ai_disclosure") is True,
        })
        shot_cursor += duration + (NEWS_SCENE_GAP if index < len(scenes) else 0.0)

    # Persist the shared project-wide style bible & honest scorecard (without
    # replacing approved news footage/stills with generic cards).
    from core.production_package import (
        write_package_audit,
        write_package_scorecard,
        write_reproducibility_manifest,
    )
    from core.visual_style_bible import resolve_style_bible
    style_bible = resolve_style_bible(
        topic=str(script.get("topic") or script.get("title") or "daily news"),
        category="current_affairs",
        pipeline="news",
        style_override=script.get("visual_style") or script.get("style"),
    )
    write_json(outdir / "visual_style_bible.json", style_bible)
    scorecard = write_package_scorecard(outdir)
    _stage("editing", "done", visual=str(visual_path.name))
    _stage("mastering", "done", music="original_synthesised_instrumental")
    _stage("qa", "done", scorecard_total=scorecard.get("total_earned"))
    _stage("export", "done", video=str(final_path))

    stages = None
    if stage_ledger is not None:
        try:
            # Research happens upstream of this function: the daily-news workflow
            # researches, writes and approves the script in an earlier step, then
            # hands the approved package here. The evidence still exists, so it is
            # recorded as reused rather than claimed or dropped -- and if the script
            # carries no source references at all, the contract refuses to call the
            # build a success.
            sourced = sum(1 for scene in scenes if scene.get("source_ids"))
            if sourced:
                stage_ledger.reused("research", scenes_with_source_refs=sourced,
                                    of=len(scenes), provenance="approved news script")
            else:
                stage_ledger.skipped("research", "no source references in the approved script")
            stages = stage_ledger.finalize(overall_status="success")
        except Exception as exc:  # pragma: no cover - observability only
            print(f"WARNING: news stage finalization failed: {exc}")
    manifest = {
        "status": "rendered_for_human_review",
        "target_duration_seconds": script.get("target_duration_seconds"),
        "stages": stages,
        "video_path": str(final_path),
        "video_sha256": sha256_file(final_path),
        "script_sha256": script_hash,
        "captions_sha256": captions_hash,
        "voice_mix_sha256": voice_mix_hash,
        "licence_sha256": licence_hash,
        "credits_sha256": credits_hash,
        "narration_scenes": narration_scenes,
        "shots": shot_manifest,
        "duration_seconds": round(total + 0.6, 2),
        "resolution": "1080x1920",
        "fps": 30,
        "visual_renderer": visual_report,
        "visual_style_bible_theme": style_bible["theme_id"],
        "visual_style": "actual_licensed_media_and_approved_stills_with_subtle_motion",
        "production_scorecard": str(outdir / "production_scorecard.json"),
        "production_scorecard_status": scorecard["status"],
        "reproducibility_manifest": str(outdir / "reproducibility_manifest.json"),
        "package_audit": str(outdir / "package_audit.json"),
        "voice": str(voice_path),
        "audio_production_report": str(outdir / "audio_production_report.json"),
        "captions": str(ass_path),
        "licence_register": licence["csv_path"],
        "credits": licence["credits_path"],
        "human_visual_rights_fact_and_audio_review_required": True,
        "upload_performed": False,
        "publishable": False,
    }
    write_json(outdir / "production_manifest.json", manifest)
    write_reproducibility_manifest(
        outdir,
        script,
        "news",
        extra_artifacts=[
            "production_manifest.json",
            "captions.ass",
            "voice.wav",
            licence_path.name,
            credits_path.name,
        ],
    )
    write_package_audit(outdir)
    return manifest
