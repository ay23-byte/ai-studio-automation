"""Deterministic editing-defect QA for rendered video.

The acceptance for the editing mission is that videos are "coherent, polished
and free from obvious editing defects". Two defect classes were previously
unmeasured by any gate:

* **frozen video** — a stuck render, a failed Ken-Burns zoompan or a still
  card left on screen while the narration continues (``freezedetect``);
* **flash frames** — single-frame luminance spikes from broken transitions
  or bad overlay compositing (adjacent-sample YAVG analysis).

The scanner is deterministic, bounded and honest: freeze detection always
covers the full timeline; flash detection analyses bounded sampled frames and
records its sensitivity (full-rate vs sampled stride) instead of implying a
coverage it does not have. No network, no secrets; fail-closed when FFmpeg is
missing.
"""
from __future__ import annotations

from bisect import bisect_right
import json
import math
import re
import subprocess
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin, ffprobe_bin, render_timeout, tools_available

REPORT_SCHEMA = "studio.editing_defect_qa.v1"
_FREEZE_START = re.compile(r"freeze_start:\s*([0-9.]+)")
_FREEZE_DURATION = re.compile(r"freeze_duration:\s*([0-9.]+)")
_PTS_TIME = re.compile(r"pts_time:([0-9.]+)")
_YAVG = re.compile(r"YAVG=([0-9.]+)")
DEFAULT_FREEZE_NOISE = 0.003
DEFAULT_FREEZE_MIN_SECONDS = 1.2
DEFAULT_FLASH_DELTA = 0.35
# Calibrated against live runs: at near-black luma the 25% relative floor
# drops below ~1 YAVG (run 51949355619: 3.51→4.75→3.51 flagged on stock),
# which is encoder noise invisible to a viewer. A defect-grade flash moves
# luma by far more than this absolute floor in every fixture and incident.
ABSOLUTE_FLASH_FLOOR = 4.0
DEFAULT_MAX_FRAMES = 36000


class EditingDefectQAError(RuntimeError):
    """The defect scan could not be executed; nothing was measured."""


def freeze_intervals(video: str | Path, *, noise: float = DEFAULT_FREEZE_NOISE,
                     min_duration: float = DEFAULT_FREEZE_MIN_SECONDS,
                     timeout: int | None = None) -> list[dict]:
    """Return frozen segments (start, duration) of at least ``min_duration`` seconds.

    Uses FFmpeg's ``freezedetect`` over the whole timeline. A freeze that
    reaches the end of the file has no ``freeze_duration`` line; it is
    reported with ``duration: None`` and still counts as a defect.
    """
    if not all(tools_available().values()):
        raise EditingDefectQAError("FFmpeg/FFprobe are required for editing-defect QA")
    if not 0 < noise < 1 or not 0 < min_duration <= 1800:
        raise ValueError("Invalid freeze detection thresholds")
    command = [
        ffmpeg_bin(), "-nostdin", "-nostats", "-loglevel", "info", "-i", str(video),
        "-vf", f"freezedetect=n={noise:.4f}:d={min_duration}", "-f", "null", "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=min(3600, max(60, int(timeout or render_timeout()))))
    except (subprocess.SubprocessError, OSError) as exc:
        raise EditingDefectQAError(f"freeze scan failed: {exc}") from exc
    if result.returncode != 0:
        raise EditingDefectQAError(f"freeze scan failed: {result.stderr[-400:]}")
    events, intervals = [], []
    for match in _FREEZE_START.finditer(result.stderr):
        events.append({"start": float(match.group(1)), "duration": None})
    starts = iter(events)
    for match in _FREEZE_DURATION.finditer(result.stderr):
        duration = float(match.group(1))
        for event in events:
            if event["duration"] is None:
                event["duration"] = duration
                break
    intervals = [event for event in events
                 if event["duration"] is None or event["duration"] >= min_duration]
    return [{"start": event["start"],
             "duration": event["duration"],
             "end": (round(event["start"] + event["duration"], 3)
                     if event["duration"] is not None else None)}
            for event in intervals]


def _planned_cuts(path: Path | None) -> list[float]:
    """Read only ordered, contiguous scene timing from the render job."""
    if path is None:
        return []
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
            raise ValueError("expected a local timing file up to 4 MB")
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or not rows:
            raise ValueError("expected a nonempty list")
        cuts = []
        end = 0.0
        for index, row in enumerate(rows, 1):
            start, duration = float(row["start"]), float(row["duration"])
            if (row["scene"] != index or not math.isfinite(start + duration)
                    or duration <= 0 or abs(start - end) > .002 or start < 0
                    or (cuts and start <= cuts[-1])):
                raise ValueError(f"invalid scene {index}")
            if index > 1:
                cuts.append(start)
            end = start + duration
        return cuts
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise EditingDefectQAError("Invalid scene_timing.json. Regenerate the scene timeline.") from exc


def flash_events(video: str | Path, *, delta_threshold: float = DEFAULT_FLASH_DELTA,
                 max_frames: int = DEFAULT_MAX_FRAMES,
                 scene_timing: Path | None = None,
                 timeout: int | None = None) -> tuple[list[dict], dict]:
    """Detect isolated luminance spikes (flash frames) in bounded sampled frames.

    Returns ``(events, evidence)``. A flash defect is an isolated spike inside
    continuous footage: the luma leaves its level and RETURNS to it within a
    sample or two. Scene cuts (the level persists at a new value) and encoder
    noise on dark footage are legitimate, not defects. Sensitivity is honest:
    a 1–2 frame flash is only detectable when the sampling stride is 1;
    larger strides analyse the whole timeline coarsely and the evidence says so.
    """
    if not all(tools_available().values()):
        raise EditingDefectQAError("FFmpeg/FFprobe are required for editing-defect QA")
    if not 0 < delta_threshold < 1 or not 1000 <= int(max_frames) <= 400000:
        raise ValueError("Invalid flash detection thresholds")
    probe = subprocess.run(
        [ffprobe_bin(), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=nb_frames,avg_frame_rate,duration", "-of", "json", str(video)],
        capture_output=True, text=True, timeout=min(600, max(30, int(timeout or 120))))
    if probe.returncode != 0:
        raise EditingDefectQAError(f"probe failed: {probe.stderr[-300:]}")
    stream = (json.loads(probe.stdout).get("streams") or [{}])[0]
    try:
        frames = int(stream.get("nb_frames") or 0)
    except (TypeError, ValueError):
        frames = 0
    if frames <= 0 and stream.get("duration"):
        rate = stream.get("avg_frame_rate") or "0/1"
        try:
            numerator, denominator = rate.split("/")
            frames = int(float(stream["duration"]) * (float(numerator) / float(denominator or 1)))
        except (ValueError, ZeroDivisionError, TypeError):
            frames = 0
    stride = max(1, math.ceil(frames / max(1, int(max_frames)))) if frames else 1
    select = "select='not(mod(n\\,%d))',signalstats,metadata=print:file=-" % stride
    command = [
        ffmpeg_bin(), "-nostdin", "-nostats", "-loglevel", "error", "-i", str(video),
        "-vf", select, "-an", "-f", "null", "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=min(3600, max(60, int(timeout or render_timeout()))))
    except (subprocess.SubprocessError, OSError) as exc:
        raise EditingDefectQAError(f"flash scan failed: {exc}") from exc
    if result.returncode != 0:
        raise EditingDefectQAError(f"flash scan failed: {result.stderr[-400:]}")
    samples: list[tuple[float, float]] = []
    timestamp = None
    for line in result.stdout.splitlines():
        time_match = _PTS_TIME.search(line)
        if time_match:
            timestamp = float(time_match.group(1))
            continue
        luma_match = _YAVG.search(line)
        if luma_match and timestamp is not None:
            value = float(luma_match.group(1))
            if math.isfinite(value):
                samples.append((timestamp, value))
            timestamp = None
        if len(samples) > int(max_frames) * 2:
            break
    cuts = _planned_cuts(scene_timing)
    events = []
    for index in range(1, len(samples) - 1):
        previous, current, following = samples[index - 1][1], samples[index][1], samples[index + 1][1]
        rise, fall = current - previous, following - current
        # Recalibration against live CI runs:
        # - run 51908933731: compressed dark stock footage flickers by
        #   ~0.4-0.7 YAVG around luma ~21-26; a fixed 0.35 absolute threshold
        #   counted that as flashes. Require the spike to also exceed 25% of
        #   the darkest involved luma, so encoder noise never passes.
        # - run 51927165052: real stock footage with scene cuts shows V-shaped
        #   level changes across an edit point (e.g. 42.9->30.4->59.9). A flash
        #   DEFECT is an isolated spike inside continuous footage, so the luma
        #   must RETURN to its pre-spike level; a persistent level change is a
        #   cut/fade and is legitimate editing.
        noise_floor = max(delta_threshold, 0.25 * min(previous, current, following),
                          ABSOLUTE_FLASH_FLOOR)
        # The outgoing and incoming levels may differ across a real cut.
        # At native rate, a one-frame excursion well outside BOTH levels
        # still warrants inspection. A persistent step has no reversal.
        pos = bisect_right(cuts, samples[index - 1][0] + .001)
        at_cut = stride == 1 and pos < len(cuts) and cuts[pos] <= samples[index + 1][0] + .001
        before = len(events)
        if (abs(rise) > noise_floor and abs(fall) > noise_floor
                and (rise > 0) != (fall > 0)
                and (abs(following - previous) <= noise_floor
                     or (at_cut and min(abs(rise), abs(fall)) >= 45))):
            events.append({
                "timestamp": round(samples[index][0], 3),
                "luma_before": round(previous, 4), "luma_peak": round(current, 4),
                "luma_after": round(following, 4),
            })
        elif (index + 2 < len(samples) and abs(rise) > noise_floor and current == following):
            # Two-frame flash: bright plateau between two calm samples.
            tail = samples[index + 2][1]
            tail_floor = max(delta_threshold, 0.25 * min(previous, current, tail),
                             ABSOLUTE_FLASH_FLOOR)
            if (abs(tail - following) > tail_floor and (tail - following) * rise < 0
                    and abs(tail - previous) <= tail_floor):
                events.append({
                    "timestamp": round(samples[index][0], 3),
                    "luma_before": round(previous, 4), "luma_peak": round(current, 4),
                    "luma_after": round(tail, 4),
                })
        if at_cut and len(events) > before:
            events[-1]["cut_seconds"] = cuts[pos]
        if len(events) >= 64:
            break
    evidence = {
        "planned_cuts": len(cuts),
        "frames_in_stream": frames,
        "sampling_stride": stride,
        "sampled_frames": len(samples),
        "flash_sensitivity": "full_rate" if stride == 1 else f"sampled_every_{stride}_frames",
        "delta_threshold": delta_threshold,
        "flash_noise_floor_rule": "max(delta_threshold, 0.25 * min involved luma, 4.0 absolute)",
        "flash_return_rule": "return to baseline or a native-rate spike >=45 luma beyond both sides at a planned cut",
    }
    return events, evidence


def scan(video: str | Path, *, freeze_noise: float = DEFAULT_FREEZE_NOISE,
         freeze_min_seconds: float = DEFAULT_FREEZE_MIN_SECONDS,
         flash_delta: float = DEFAULT_FLASH_DELTA,
         max_frames: int = DEFAULT_MAX_FRAMES, scene_timing: Path | None = None) -> dict:
    """Full editing-defect scan; PASS only with no frozen segment and no flash."""
    video = Path(video)
    if not video.is_file():
        raise EditingDefectQAError(f"Video not found: {video}")
    freezes = freeze_intervals(video, noise=freeze_noise, min_duration=freeze_min_seconds)
    flashes, evidence = flash_events(video, delta_threshold=flash_delta, max_frames=max_frames,
                                    scene_timing=scene_timing)
    issues = []
    for interval in freezes:
        issues.append(
            f"frozen video segment at {interval['start']:.2f}s "
            f"(duration {interval['duration'] if interval['duration'] is not None else 'until end'})")
    for event in flashes:
        issues.append(
            f"flash frame at {event['timestamp']:.2f}s "
            f"(luma {event['luma_before']}→{event['luma_peak']}→{event['luma_after']})")
    return {
        "schema": REPORT_SCHEMA,
        "status": "FAIL" if issues else "PASS",
        "issues": issues,
        "evidence": {"freeze_intervals": freezes, "flash_events": flashes,
                     "freeze_noise": freeze_noise,
                     "freeze_min_seconds": freeze_min_seconds, **evidence},
        "production_certified": False,
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--freeze-min-seconds", type=float, default=DEFAULT_FREEZE_MIN_SECONDS)
    args = parser.parse_args()
    try:
        report = scan(args.video, freeze_min_seconds=args.freeze_min_seconds)
    except EditingDefectQAError as exc:
        print(f"::error title=Editing defect QA failed::{exc}", flush=True)
        return 1
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "issues": report["issues"]}, sort_keys=True))
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
