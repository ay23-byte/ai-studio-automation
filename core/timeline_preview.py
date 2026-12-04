"""FFmpeg draft exports with reusable, content-addressed visual segments."""

import hashlib
import os
import tempfile
from pathlib import Path

from filelock import FileLock, Timeout

from core import asset_studio, config, ffmpeg_utils, timeline
from core.jobs import stable_hash

_FPS = timeline.FPS
_ENCODER = ("-c:v", "libx264", "-preset", "fast", "-crf", "21", "-threads", "2", "-pix_fmt", "yuv420p")


def _project_dir(project_id: int) -> Path:
    return config.BUILD_DIR / "timeline_previews" / str(project_id)


def get_preview(project_id: int, version_id: int) -> Path | None:
    timeline.get_version(project_id, version_id)
    preview = _project_dir(project_id) / f"draft-{version_id}.mp4"
    return preview if preview.is_file() and not preview.is_symlink() and preview.stat().st_size else None


def _read_asset(project_id: int, asset_id: str) -> tuple[dict, Path]:
    asset = asset_studio.get_asset(project_id, asset_id)
    path = asset_studio.asset_path(project_id, asset_id)
    with path.open("rb") as handle:
        checksum = hashlib.file_digest(handle, "sha256").hexdigest()
    if checksum != asset["media"]["sha256"]:
        raise ValueError("A referenced asset changed on disk. Select a fresh asset.")
    return asset, path


def _srt_time(frames: int) -> str:
    milliseconds = round(frames * 1000 / _FPS)
    seconds, milliseconds = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"


def _visual(cache: Path, directory: Path, media: tuple[dict, Path], clip: dict,
            width: int, height: int) -> tuple[Path, bool]:
    asset, source = media
    kind = asset_studio.ASSET_TYPES[asset["provider"]][1]
    key = stable_hash("preview-v1", asset["media"]["sha256"], kind, clip["start_frame"], clip["frames"], width, height)
    destination = cache / f"{key}.mp4"
    if destination.is_file() and destination.stat().st_size > 0:
        return destination, True

    incoming = directory / f"{key}.mp4"
    cmd = [ffmpeg_utils.ffmpeg_bin(), "-nostdin", "-y", "-v", "error", "-filter_threads", "2"]
    if kind == "image":
        cmd += ["-loop", "1", "-framerate", str(_FPS)]
    else:
        cmd += ["-ss", f'{clip["start_frame"] / _FPS:.6f}']
    scale = (f"fps={_FPS},scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
             f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
    ffmpeg_utils.run(cmd + ["-i", source, "-map", "0:v:0", "-vf", scale, "-frames:v", str(clip["frames"]),
                            "-an", *_ENCODER, incoming], timeout=90)
    actual = ffmpeg_utils.probe_duration(incoming)
    if abs(actual - clip["frames"] / _FPS) > 1 / _FPS + 0.001:
        raise RuntimeError("A source clip ended before its requested edit point.")
    os.replace(incoming, destination)
    return destination, False


def _render(project_id: int, master: dict, output: Path, checkpoint, publish) -> dict:
    sizes = (1280, 720) if master["format"] == "longform" else (720, 1280)
    source_ids = {clip["asset_id"] for clip in master["visuals"]}
    audio = master["audio"]
    if audio:
        source_ids.add(audio["asset_id"])
    checkpoint("Checking source assets")
    sources = {asset_id: _read_asset(project_id, asset_id) for asset_id in source_ids}
    cache = output.parent / "segments"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        directory = Path(work)
        segments = []
        for index, clip in enumerate(master["visuals"], 1):
            checkpoint(f'Preparing visual {index} of {len(master["visuals"])}')
            segments.append(_visual(cache, directory, sources[clip["asset_id"]], clip, *sizes))

        # The concat list points to fixed hexadecimal names under this project. Paths from user input never enter it.
        concat = directory / "concat.txt"
        concat.write_text("".join(f"file '../{cache.name}/{path.name}'\n" for path, _ in segments), encoding="utf-8")
        draft = directory / "preview.mp4"
        cmd = [ffmpeg_utils.ffmpeg_bin(), "-nostdin", "-y", "-v", "error", "-filter_threads", "2",
               "-f", "concat", "-safe", "0", "-i", concat]
        if audio:
            cmd += ["-i", sources[audio["asset_id"]][1]]
        cmd += ["-map", "0:v:0"]
        if audio:
            offset_ms = round(audio["offset_frames"] * 1000 / _FPS)
            cmd += ["-map", "1:a:0", "-af", f"adelay={offset_ms}:all=1,volume={audio['volume']},apad",
                    "-c:a", "aac", "-b:a", "160k"]
        else:
            cmd += ["-an"]
        if master["captions"]:
            captions = directory / "captions.srt"
            captions.write_text("\n".join(
                f"{number}\n{_srt_time(cue['start_frame'])} --> {_srt_time(cue['end_frame'])}\n{cue['text']}\n"
                for number, cue in enumerate(master["captions"], 1)
            ), encoding="utf-8")
            cmd += ["-vf", ffmpeg_utils.subtitles_filter(captions), *_ENCODER]
        else:
            cmd += ["-c:v", "copy"]
        duration = master["total_frames"] / _FPS
        checkpoint("Encoding the preview")
        ffmpeg_utils.run(cmd + ["-t", f"{duration:.6f}", "-movflags", "+faststart", draft], timeout=180)
        checkpoint("Checking the exported preview")
        probe = ffmpeg_utils.probe_streams(draft)
        if (not probe["has_video"] or bool(audio) != probe["has_audio"]
                or (probe["width"], probe["height"]) != sizes
                or abs(probe["duration_seconds"] - duration) > 0.08):
            raise RuntimeError("The exported file does not match the timeline.")
        publish(draft, output)
        return {"path": output, "segments_reused": sum(reused for _, reused in segments), "duration_seconds": duration}


def _no_checkpoint(_message: str) -> None:
    pass


def render_preview(project_id: int, version_id: int, *, checkpoint=_no_checkpoint, publish=os.replace) -> dict:
    master = timeline.get_version(project_id, version_id)["timeline"]
    ffmpeg_utils.require_tools()
    directory = _project_dir(project_id)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(directory / ".render.lock"), timeout=0):
            return _render(project_id, master, directory / f"draft-{version_id}.mp4", checkpoint, publish)
    except Timeout:
        raise ValueError("This project is already rendering a preview.") from None
