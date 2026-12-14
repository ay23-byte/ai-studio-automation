"""Trim black leaders and tails out of source clips before rendering.

Root cause addressed (mission §9.2/§9.7): stock-footage clips often open or
close with one to two seconds of pure black. The segment builders loop those
clips straight into the timeline, so the black leader lands inside a scene,
the black-frame gate (>3% of programme) correctly refuses the render, and the
whole production fails after a full render instead of at segment build time.

This is the bounded repair step for that defect: inspect the source once,
regenerate only the affected artifact (a trimmed copy next to the work
directory), and leave already-clean sources untouched. A fully black source
cannot be repaired here and raises immediately — substituting different
footage is an asset-stage decision, never a silent editor rewrite.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin, ffprobe_bin

_BLACK_EVENT = re.compile(
    r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)")


def _duration(path: Path) -> float:
    out = subprocess.check_output(
        [ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        stderr=subprocess.DEVNULL, timeout=60).decode().strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def content_window(path: Path | str, *, threshold: float = 0.05,
                   min_black: float = 0.5, timeout: int = 300) -> tuple[float, float] | None:
    """Return ``(start, end)`` of the clip's non-black content span.

    ``None`` means the whole clip is black (unrepairable here). Leading and
    trailing black runs are excluded; black in the MIDDLE is left alone —
    splitting around it would change edit rhythm and is the QA gate's job to
    catch after render.
    """
    path = Path(path)
    try:
        total = _duration(path)
    except Exception as exc:  # noqa: BLE001 — corrupt/unreadable source fails closed
        raise RuntimeError(
            f"cannot inspect source clip {path.name}: {type(exc).__name__}") from exc
    if total <= 0:
        return None
    result = subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(path),
         "-vf", f"blackdetect=d={min_black}:pix_th={threshold}",
         "-an", "-f", "null", "-"],
        capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(
            f"cannot scan source clip {path.name} for black frames "
            f"(ffprobe/ffmpeg exit {result.returncode})")
    log = (result.stderr or "") + (result.stdout or "")
    events = [{"start": float(a), "end": float(b), "duration": float(c)}
              for a, b, c in _BLACK_EVENT.findall(log)]
    start, end = 0.0, total
    for event in events:
        if event["start"] <= 0.05 and event["duration"] >= min_black:
            start = max(start, event["end"])
        if event["end"] >= total - 0.05 and event["duration"] >= min_black:
            end = min(end, event["start"])
    if end - start < max(0.5, total * 0.05):
        return None
    return (start, end)


def sanitize_clip(source: Path | str, work_dir: Path | str, name: str = "clean") -> Path:
    """Return a clip safe to loop into a segment: original if clean, else a
    trimmed copy in ``work_dir``. Raises when the source is entirely black."""
    source = Path(source)
    window = content_window(source)
    if window is None:
        raise RuntimeError(
            f"source clip {source.name} is entirely black; it cannot be repaired "
            "at render time and must be replaced at the asset stage")
    start, end = window
    total = _duration(source)
    if start <= 0.05 and end >= total - 0.05:
        return source                       # already clean: zero extra cost
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    target = work_dir / f"{name}_{source.stem}.mp4"
    command = [ffmpeg_bin(), "-y", "-loglevel", "error"]
    if start > 0.05:
        command += ["-ss", f"{start:.3f}"]
    command += ["-i", str(source)]
    if end < total - 0.05:
        command += ["-t", f"{end - start:.3f}"]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                "-pix_fmt", "yuv420p", "-an", str(target)]
    subprocess.run(command, capture_output=True, text=True, timeout=600, check=True)
    if not target.is_file() or target.stat().st_size < 1000:
        raise RuntimeError(f"could not trim black from source clip {source.name}")
    return target
