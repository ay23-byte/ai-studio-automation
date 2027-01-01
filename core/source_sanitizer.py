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


def content_segments(path: Path | str, *, threshold: float = 0.05,
                     min_black: float = 0.5, timeout: int = 300,
                     grade: float = 0.0
                     ) -> tuple[float, list[tuple[float, float]]]:
    """Return ``(total_duration, [(start, end), ...])`` of non-black spans.

    An empty span list means the whole clip is black (unrepairable here).
    Leaders, tails AND middle black runs are all excluded — a stock clip with
    a dead section must not put black frames anywhere in the timeline.

    ``grade`` models the brightness reduction the segment renderer applies
    (``eq=brightness``): content that is *just* above the black threshold in
    the source lands below it AFTER grading, so the scan must see what the
    timeline will see — otherwise a near-black source passes inspection and
    renders as a black scene.
    """
    path = Path(path)
    try:
        total = _duration(path)
    except Exception as exc:  # noqa: BLE001 — corrupt/unreadable source fails closed
        raise RuntimeError(
            f"cannot inspect source clip {path.name}: {type(exc).__name__}") from exc
    if total <= 0:
        return 0.0, []
    prefix = f"eq=brightness=-{abs(float(grade)):.3f}," if grade else ""
    result = subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(path),
         "-vf", f"{prefix}blackdetect=d={min_black}:pix_th={threshold}",
         "-an", "-f", "null", "-"],
        capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(
            f"cannot scan source clip {path.name} for black frames "
            f"(ffprobe/ffmpeg exit {result.returncode})")
    log = (result.stderr or "") + (result.stdout or "")
    events = sorted(
        ({"start": float(a), "end": float(b), "duration": float(c)}
         for a, b, c in _BLACK_EVENT.findall(log)),
        key=lambda item: item["start"])
    spans, cursor = [], 0.0
    for event in events:
        if event["start"] > cursor + 0.05:
            spans.append((cursor, min(event["start"], total)))
        cursor = max(cursor, event["end"])
    if cursor < total - 0.05:
        spans.append((cursor, total))
    spans = [(a, b) for a, b in spans if b - a >= max(0.2, min_black / 2)]
    return total, spans


def content_window(path: Path | str, *, threshold: float = 0.05,
                   min_black: float = 0.5, timeout: int = 300) -> tuple[float, float] | None:
    """Return ``(start, end)`` covering every non-black span, or ``None``."""
    total, spans = content_segments(path, threshold=threshold,
                                    min_black=min_black, timeout=timeout)
    if not spans:
        return None
    return (spans[0][0], spans[-1][1])


def sanitize_clip(source: Path | str, work_dir: Path | str, name: str = "clean",
                  *, grade: float = 0.0) -> Path:
    """Return a clip safe to loop into a segment: original if clean, else a
    copy with every black span removed, in ``work_dir``. Raises when the
    source has no usable non-black content.

    ``grade`` is the brightness reduction the CALLING segment renderer
    applies (shorts video: 0.10 headroom over ``eq=-0.08``; longform: 0.05;
    news brightens, so 0). Content that would render black after that grade
    is removed before the timeline is built."""
    source = Path(source)
    total, spans = content_segments(source, grade=grade)
    if not spans:
        raise RuntimeError(
            f"source clip {source.name} has no usable non-black content; it "
            "cannot be repaired at render time and must be replaced at the "
            "asset stage")
    if (len(spans) == 1 and spans[0][0] <= 0.05
            and spans[0][1] >= total - 0.05):
        return source                       # already clean: zero extra cost
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    target = work_dir / f"{name}_{source.stem}.mp4"
    # Keep every usable span, in order, dropping only black — leaders, tails
    # and dead middle sections all disappear from the looped output.
    filters, labels = [], []
    for index, (start, end) in enumerate(spans):
        label = f"[s{index}]"
        filters.append(
            f"[0:v]trim=start={start:.3f}:end={end:.3f},"
            f"setpts=PTS-STARTPTS{label}")
        labels.append(label)
    join = "".join(labels)
    filter_graph = (";".join(filters)
                    + (f";{join}concat=n={len(spans)}:v=1:a=0[out]"
                       if len(spans) > 1 else f";[s0]null[out]"))
    command = [ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(source),
               "-filter_complex", filter_graph, "-map", "[out]",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
               "-pix_fmt", "yuv420p", "-an", str(target)]
    subprocess.run(command, capture_output=True, text=True, timeout=600, check=True)
    if not target.is_file() or target.stat().st_size < 1000:
        raise RuntimeError(f"could not trim black from source clip {source.name}")
    # Revalidate the repaired artifact with the same grade-aware scan
    # (§9.7 step 5): the trimmed copy must contain no black run once graded
    # and must still have usable content.
    check = subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-nostats", "-i", str(target),
         "-vf", (f"eq=brightness=-{grade:.3f}," if grade else "")
                + "blackdetect=d=0.5:pix_th=0.05",
         "-an", "-f", "null", "-"],
        capture_output=True, text=True, timeout=300)
    log = (check.stderr or "") + (check.stdout or "")
    _, remaining = content_segments(target, grade=grade)
    if not remaining or _BLACK_EVENT.search(log):
        raise RuntimeError(
            f"sanitized clip {source.name} failed revalidation after black "
            "removal; it must be replaced at the asset stage")
    return target
