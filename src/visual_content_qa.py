"""Mission 04: inspect a *rendered* video for the defects a file-size check cannot see.

Why this module exists
----------------------
Every engine in this repository currently proves itself the same way::

    if not path.is_file() or not path.stat().st_size:
        raise RuntimeError(f"Missing render: {path}")
    run("ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-")

That proves a container parses. It does not prove anything was *drawn*. A Manim scene
whose objects all landed off-screen, a Blender render of an empty collection, a Remotion
composition stuck on frame zero and a video encoder fed a single still image all satisfy
it perfectly. The tree does already inspect pictures, and the division of labour matters.
``core.quality.inspect_video`` runs ``blackdetect``/``freezedetect`` plus perceptual-hash
near-duplicate detection over the *finished programme*, and ``core.source_sanitizer`` cuts
black leaders out of stock clips. Neither one looks at an individual generated asset on its
way in. ``core/animation_integration._motion_check`` was the only per-asset content check, and
its bar was four changed pixels out of 14,400 -- 0.03% of the frame -- so a still slide with a
small travelling marker was accepted as animation. Nothing detected single-frame flashes at all.

This module is therefore the **asset-level** gate: it runs where a render is still replaceable,
so a bad Manim scene fails at the scene instead of surfacing as a black-frame violation after a
multi-minute programme build has already spent the time budget. Its programme-level counterpart
stays ``core.quality.inspect_video``, and the two are deliberately not merged -- one must reject
a single defective clip, the other must tolerate an intentional fade-out.

Design rules, inherited from Missions 01-03
-------------------------------------------
* **One decode.** All metrics come from a single small-frame sampling pass, because this
  runs on 2-CPU boxes with no GPU and on top of a render that already cost far more.
* **Absence of evidence is not a pass.** With no FFmpeg the module raises. A tool that
  could not run must never return a green report.
* **Intentional stillness is not a defect.** A documentary legitimately holds a archival
  photo, so a still span is REPORTED and only fails when the caller asked for motion
  (``expect_motion=True``) or when the whole clip is static.
* **Suspicion is labelled suspicion.** Letterboxing is reported as ``letterbox_suspected``
  with its measurements; the module will not assert intent about a dark frame.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
from pathlib import Path

from core.ffmpeg_utils import FFmpegUnavailable, ffmpeg_bin, ffprobe_bin, tools_available

# Sampling geometry. 96x54 keeps one pass over a 30-minute master under a second of CPU
# while still resolving gross composition; every threshold below is in this space.
SAMPLE_WIDTH = 96
SAMPLE_HEIGHT = 54
SAMPLE_FPS = 10.0
MAX_SAMPLED_FRAMES = 900          # 90 s of coverage; longer renders sample the head

# Thresholds. Values are 8-bit luma, and the defaults are deliberately conservative:
# this gate exists to catch renders that are *obviously* wrong, not to grade taste.
BLACK_FRAME_MEAN = 8.0            # whole frame near-black
BLACK_FRAME_MAX = 24.0            # ... with no bright pixels either
FLASH_DELTA = 45.0                # single-frame luma jump away from both neighbours
FROZEN_PAIR_DELTA = 0.6           # retained as the reported diagnostic, not the decision
# A frame pair counts as frozen only when essentially NO pixel moved. Mean-luma delta was the
# first choice and it is wrong for the dominant case here: a Manim/Blender line-art render on a
# dark background moves ~0.08% of pixels per step while shifting average luma by 0.025, which a
# 0.6 threshold reads as a dead frame -- measured on CI as "longest frozen span 4.1s" on a clip
# whose accumulated change was 10.8%. A genuinely held still frame is 0.000% on both signals, so
# the pixel-count test separates them without weakening either.
FROZEN_PIXEL_EPSILON = 0.0001
STATIC_PIXEL_FRACTION = 0.005     # 0.5% of the frame moving in one step = movement
# How much of the frame must have moved *at some point* during the clip for it to count as
# dynamic. This cannot be the per-step measure: a Manim `Create(Circle())` draws a thin
# stroke, so only ~0.3% of pixels change between samples even though the finished frame is
# unmistakably different from the first one. Grading instantaneous change rejected a genuine
# scientific animation, which is worse than the static slides this gate exists to catch.
MIN_CHANGED_REGION_FRACTION = 0.015
# And how much of the frame must differ between the first and the last sampled frame. The
# two signals answer different lies: a clip where one small dot orbits accumulates a wide
# union of changed pixels while its frames end where they began, and a real progressive draw
# (Manim `Create`) changes a thin stroke per step while ending unmistakably different.
MIN_NET_CHANGE_FRACTION = 0.010
# How many consecutive frames may deviate and still count as a flash artefact. One frame was
# too narrow -- a 2-frame spike at 25 fps is an 80 ms white pop and still a defect -- while
# anything longer is an editorial transition rather than a corrupt packet, and flagging those
# would make the detector noise.
MAX_FLASH_RUN_FRAMES = 3
# "Static" reserves the FAIL for a render in which nothing moved at all, anywhere, at any point.
# Anything above this epsilon gets the marginal-motion REVIEW instead, because the CI run of
# this gate measured a genuine Manim Create(Circle()) at 0.87% accumulated change and a per-step
# counter cannot see a thin stroke at all once frames are sampled at 96x54. Small real motion is
# "inspect this", not "you submitted a still image".
STATIC_EPSILON_FRACTION = 0.001
MAX_STATIC_HOLD_SECONDS = 4.0     # longer still hold needs a reason
MAX_BLACK_FRACTION = 0.20         # a fifth of the clip black is a failure, not a fade
DURATION_TOLERANCE_SECONDS = 0.35
DURATION_TOLERANCE_FRACTION = 0.02


def _env_number(name: str, default: float) -> float:
    """Threshold override, forgiving of garbage: a typo must not disable a gate."""
    raw = os.getenv(name, "").strip()
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if math.isfinite(value) else default


def thresholds() -> dict:
    """The exact numbers a verdict was reached with, so reports stay re-checkable."""
    return {
        "sample_fps": SAMPLE_FPS,
        "sample_size": [SAMPLE_WIDTH, SAMPLE_HEIGHT],
        "black_frame_mean": _env_number("STUDIO_BLACK_FRAME_MEAN", BLACK_FRAME_MEAN),
        "black_frame_max": _env_number("STUDIO_BLACK_FRAME_MAX", BLACK_FRAME_MAX),
        "flash_delta": _env_number("STUDIO_FLASH_DELTA", FLASH_DELTA),
        "flash_scan_frames": _env_number("STUDIO_FLASH_SCAN_FRAMES", 60000),
        "max_flash_run_frames": _env_number("STUDIO_FLASH_RUN", MAX_FLASH_RUN_FRAMES),
        "frozen_pair_delta": _env_number("STUDIO_FROZEN_PAIR_DELTA", FROZEN_PAIR_DELTA),
        "frozen_pixel_epsilon": _env_number("STUDIO_FROZEN_PIXEL_EPSILON", FROZEN_PIXEL_EPSILON),
        "static_pixel_fraction": _env_number("STUDIO_STATIC_PIXEL_FRACTION", STATIC_PIXEL_FRACTION),
        "static_epsilon_fraction": _env_number("STUDIO_STATIC_EPSILON", STATIC_EPSILON_FRACTION),
        "min_changed_region_fraction": _env_number("STUDIO_MIN_CHANGED_REGION", MIN_CHANGED_REGION_FRACTION),
        "min_net_change_fraction": _env_number("STUDIO_MIN_NET_CHANGE", MIN_NET_CHANGE_FRACTION),
        "max_static_hold_seconds": _env_number("STUDIO_MAX_STATIC_HOLD", MAX_STATIC_HOLD_SECONDS),
        "max_black_fraction": _env_number("STUDIO_MAX_BLACK_FRACTION", MAX_BLACK_FRACTION),
    }


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _probe_dimensions(path) -> tuple[int | None, int | None, float | None]:
    """Width, height and duration.

    ffprobe is the accurate route, but CI images and developer sandboxes frequently ship
    ffmpeg alone (the pip-delivered builds do exactly that), and a visual gate that dies
    for a missing optional binary is a gate that gets switched off. So the fallback reads
    the same facts from ffmpeg's own stderr rather than reporting nothing.
    """
    if tools_available().get("ffprobe"):
        result = subprocess.run([ffprobe_bin(), "-v", "error", "-show_streams",
                                 "-show_format", "-of", "json", str(path)],
                                capture_output=True, text=True, check=True, timeout=120)
        data = json.loads(result.stdout or "{}")
        video = next((s for s in (data.get("streams") or [])
                      if s.get("codec_type") == "video"), {})
        width, height = video.get("width"), video.get("height")
        duration = None
        try:
            num, den = str(video.get("avg_frame_rate") or "0/1").split("/")
            fps = float(num) / float(den) if float(den) else None
        except (ValueError, ZeroDivisionError):
            fps = None
        try:
            duration = float((data.get("format") or {}).get("duration"))
        except (TypeError, ValueError):
            duration = None
        if width and height:
            return int(width), int(height), duration
    # ffmpeg fallback: "Stream #0:0: ... Video: h264 ... 1920x1080 ..." and "Duration: 00:00:03.00".
    result = subprocess.run([ffmpeg_bin(), "-hide_banner", "-i", str(path), "-f", "null", "-"],
                            capture_output=True, text=True, timeout=300)
    blob = (result.stderr or "") + (result.stdout or "")
    match = re.search(r"Video:[^\n]*?\b(\d{2,5})x(\d{2,5})", blob)
    width = int(match.group(1)) if match else None
    height = int(match.group(2)) if match else None
    duration = None
    found = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)", blob)
    if found:
        duration = int(found.group(1)) * 3600 + int(found.group(2)) * 60 + float(found.group(3))
    return width, height, duration


def _sample_frames(path, *, fps: float = SAMPLE_FPS, limit: int = MAX_SAMPLED_FRAMES) -> bytes:
    """Decode one small grayscale clip into raw frames."""
    decoder = ffmpeg_bin()
    if not tools_available().get("ffmpeg"):
        raise FFmpegUnavailable("FFmpeg is required to inspect rendered visuals")
    frame_bytes = SAMPLE_WIDTH * SAMPLE_HEIGHT

    def decode(chain):
        return subprocess.run(
            [decoder, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-i", str(path),
             "-vf", chain, "-frames:v", str(limit), "-f", "rawvideo", "-"],
            capture_output=True, timeout=900, check=True).stdout

    resampled = f"fps={fps:.8f}," if fps else ""
    try:
        data = decode(f"{resampled}scale={SAMPLE_WIDTH}:{SAMPLE_HEIGHT}:flags=area,format=gray")
    except subprocess.CalledProcessError:
        data = b""
    if len(data) < frame_bytes:
        # The fps filter emits nothing for a single-frame input, so a PNG asset (which the
        # CI render smoke validates through this same call) and any stream with absent rate
        # metadata must be sampled without it rather than reported as unrenderable.
        data = decode(f"scale={SAMPLE_WIDTH}:{SAMPLE_HEIGHT}:flags=area,format=gray")
    if len(data) < frame_bytes:
        raise ValueError(f"Rendered visual produced no decodable frames: {path}")
    remainder = len(data) % frame_bytes
    return data[: len(data) - remainder] if remainder else data


def _luma_series(path, *, max_frames: int = 60000) -> list[float]:
    """Mean luma of EVERY frame at the source frame rate, from a 16x9 decode.

    Flash detection cannot run on the 10 fps sample used for the other metrics: a single
    white frame in a 30 fps clip is a 33 ms event that the sampler simply steps over. This was
    measured, not theorised -- the 10 fps pass returned PASS for a one-frame white spike.
    Shrinking each frame to 144 bytes instead of dropping frames keeps full temporal coverage
    at a cost that stays trivial even for a five-minute graphic, and the bound is reported as
    ``flash_scan_frames`` so partial coverage of a long file is visible rather than implied.
    """
    decoder = ffmpeg_bin()
    result = subprocess.run(
        [decoder, "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-i", str(path),
         "-vf", "scale=16:9:flags=area,format=gray", "-frames:v", str(max_frames),
         "-f", "rawvideo", "-"],
        capture_output=True, timeout=1800, check=True)
    chunk = 16 * 9
    frames = len(result.stdout) // chunk
    return [sum(result.stdout[start:start + chunk]) / chunk for start in range(0, frames * chunk, chunk)]


def inspect_render(path, *, expected_seconds: float | None = None,
                   expected_aspect: str | None = None, expect_motion: bool = True) -> dict:
    """Measure a rendered visual and decide whether it is usable as delivered.

    ``expected_seconds`` pins timeline preservation (a transition that silently eats 0.4 s
    of a 60 s scene is otherwise invisible until the subtitles drift). ``expected_aspect``
    is "9:16" or "16:9" for aspect-ratio-specific composition. ``expect_motion`` should be
    True for anything the mission calls a dynamic graphic and False for legitimate stills.
    """
    limits = thresholds()
    width, height, duration = _probe_dimensions(path)
    raw = _sample_frames(path, fps=limits["sample_fps"])
    size = SAMPLE_WIDTH * SAMPLE_HEIGHT
    frames = [raw[start:start + size] for start in range(0, len(raw), size)]
    sampled_seconds = len(frames) / limits["sample_fps"] if limits["sample_fps"] else 0.0

    means = [sum(frame) / size for frame in frames]
    peaks = [max(frame) for frame in frames]
    # Per-pair change statistics: how much of the frame moved, and by how much.
    pairs = []
    for left, right in zip(frames, frames[1:]):
        moved = sum(1 for a, b in zip(left, right) if abs(a - b) >= 6) / size
        pairs.append({"moved_fraction": moved, "mean_delta": sum(abs(a - b) for a, b in zip(left, right)) / size})
    deltas = [pair["mean_delta"] for pair in pairs]
    moved_fractions = [pair["moved_fraction"] for pair in pairs]

    # --- black frames -------------------------------------------------------------
    black_indexes = [index for index, (mean, peak) in enumerate(zip(means, peaks))
                     if mean <= limits["black_frame_mean"] and peak <= limits["black_frame_max"]]
    black_fraction = len(black_indexes) / len(frames)

    # --- frozen spans -------------------------------------------------------------
    frozen_pairs = [moved <= limits["frozen_pixel_epsilon"] for moved in moved_fractions]
    longest_frozen, run = 0.0, 0
    for flag in frozen_pairs:
        run = run + 1 if flag else 0
        longest_frozen = max(longest_frozen, run / limits["sample_fps"])

    # --- flash frames -------------------------------------------------------------
    # Isolated single-frame luma spikes, scanned at the native frame rate (see
    # _luma_series). The isolation test demands that the two neighbours AGREE with each
    # other while the frame in the middle disagrees with both: a legitimate edit cut has a
    # bright side and a dark side, so it never satisfies this, which is exactly what keeps
    # ordinary cutting out of a defect list that would otherwise be ignored as noise.
    flash_series, flash_frames = [], 0
    try:
        flash_series = _luma_series(path, max_frames=int(limits["flash_scan_frames"]))
        flash_frames = len(flash_series)
    except Exception as exc:  # a scan that cannot run must not invent a clean result
        flash_series = []
        flash_scan_error = f"{type(exc).__name__}: {str(exc)[:120]}"
    else:
        flash_scan_error = None
    agreement = limits["flash_delta"] / 3.0
    delta = limits["flash_delta"]
    max_run = max(1, int(limits["max_flash_run_frames"]))
    flash_indexes: list[int] = []
    index = 1
    while index < len(flash_series) - 1:
        matched = 0
        for run in range(1, max_run + 1):
            last = index + run - 1                      # inclusive final frame of the run
            if last > len(flash_series) - 2:
                break
            left, right = flash_series[index - 1], flash_series[last + 1]
            if abs(left - right) > agreement:
                continue                                # the two sides disagree: this is a cut
            if all(abs(flash_series[k] - left) >= delta and abs(flash_series[k] - right) >= delta
                   for k in range(index, last + 1)):
                flash_indexes.extend(range(index, last + 1))
                matched = run
                break
        index += matched or 1

    # --- motion -------------------------------------------------------------------
    # Accumulated change: the union of every pixel that moved at any point, so progressive
    # drawing animations count, and the first-to-last delta, which catches a clip that only
    # wobbles and returns to where it started.
    ever_moved = [0] * size
    for left, right in zip(frames, frames[1:]):
        for index in range(size):
            if abs(left[index] - right[index]) >= 6:
                ever_moved[index] = 1
    changed_region_fraction = sum(ever_moved) / size if frames else 0.0
    net_change_fraction = (sum(1 for left, right in zip(frames[0], frames[-1]) if abs(left - right) >= 6) / size
                           if len(frames) > 1 else 0.0)
    # First-vs-last alone punishes a scene that fades out -- the CI Manim fixture ends on black,
    # so its net change measured 0.0000 even though 10.8% of the frame had animated through it.
    # The question "did this clip ever differ from how it started" is the one the static and
    # marginal rules actually need, so scan the whole clip against frame zero (bounded: comparing
    # every 1/60th sample keeps the cost flat for long assets).
    stride = max(1, len(frames) // 60)
    peak_first_delta_fraction = 0.0
    if len(frames) > 1:
        first = frames[0]
        for offset in range(1, len(frames), stride):
            frame = frames[offset]
            peak_first_delta_fraction = max(peak_first_delta_fraction,
                                            sum(1 for a, b in zip(first, frame) if abs(a - b) >= 6) / size)
    differed_fraction = max(net_change_fraction, peak_first_delta_fraction)
    static_pairs = sum(1 for moved in moved_fractions if moved < limits["static_pixel_fraction"])
    static_fraction = static_pairs / len(moved_fractions) if moved_fractions else 1.0
    moving_pairs = len(moved_fractions) - static_pairs
    mean_motion = sum(moved_fractions) / len(moved_fractions) if moved_fractions else 0.0
    # Static means both readings are small: nothing ever moved anywhere, and the clip did not
    # end meaningfully different from how it started. Requiring both is what keeps a genuine
    # progressive animation from being reported as a still slide.
    # FAIL is reserved for a render in which nothing ever moved; both readings must be at the
    # sampling floor. Anything that moved at all but too little to call a dynamic graphic falls
    # through to the marginal-motion REVIEW below, which is the honest disposition for the two
    # cases CI and calibration produced: a genuine thin-stroke Manim draw, and a slide carrying
    # one small travelling marker.
    step_pairs_changed = sum(1 for moved in moved_fractions if moved >= 0.0005)
    is_static = (changed_region_fraction <= limits["static_epsilon_fraction"]
                 and differed_fraction <= limits["static_epsilon_fraction"])
    marginal_motion = (not is_static) and (
        changed_region_fraction < limits["min_changed_region_fraction"]
        or differed_fraction < limits["min_net_change_fraction"])

    # --- letterboxing (reported, never asserted) ----------------------------------
    edge_rows = [0, 1, 2, SAMPLE_HEIGHT - 3, SAMPLE_HEIGHT - 2, SAMPLE_HEIGHT - 1]
    letterbox_suspected = bool(frames) and all(
        all(sum(frame[row * SAMPLE_WIDTH:(row + 1) * SAMPLE_WIDTH]) / SAMPLE_WIDTH <= 6.0
            for row in edge_rows) for frame in frames)

    failures: list[str] = []
    warnings: list[str] = []
    if not frames:
        failures.append("no decodable frames")
    if black_fraction >= 0.5:
        failures.append(f"render is {black_fraction:.0%} black frames; nothing was drawn")
    elif black_fraction > limits["max_black_fraction"]:
        failures.append(f"{len(black_indexes)} black frames exceed {limits['max_black_fraction']:.0%} of the clip")
    elif black_fraction > 0:
        warnings.append(f"{len(black_indexes)} black frame(s) at indices {black_indexes[:6]}")
    if flash_scan_error:
        warnings.append(f"flash-frame scan unavailable: {flash_scan_error}")
    if flash_indexes:
        failures.append(f"{len(flash_indexes)} flash frame(s) at {flash_indexes[:6]} "
                        f"(luma jump >= {limits['flash_delta']})")
    if expect_motion and is_static:
        failures.append(
            f"render is static: only {changed_region_fraction:.2%} of the frame ever changed "
            f"(needs {limits['min_changed_region_fraction']:.1%}); a still image was submitted "
            "as motion graphics")
    if marginal_motion:
        warnings.append(
            f"marginal motion: {changed_region_fraction:.2%} of the frame ever changed and "
            f"{net_change_fraction:.2%} net first-to-last change; inspect this before treating "
            "it as a dynamic graphic")
    if longest_frozen > limits["max_static_hold_seconds"]:
        (failures if expect_motion else warnings).append(
            f"longest frozen span {longest_frozen:.1f}s exceeds {limits['max_static_hold_seconds']:.1f}s")
    if duration is None:
        # A raster asset handed to this gate has no duration at all, and that is not a
        # defect -- the CI render smoke validates a cairosvg PNG through the same call.
        # Anything expected to move still has to be measurable.
        if expect_motion:
            failures.append("render duration could not be measured")
        else:
            warnings.append("duration could not be measured (single-image asset?)")
    elif expected_seconds is not None:
        drift = abs(duration - float(expected_seconds))
        budget = max(DURATION_TOLERANCE_SECONDS, float(expected_seconds) * DURATION_TOLERANCE_FRACTION)
        if drift > budget:
            failures.append(f"duration {duration:.2f}s is {drift:.2f}s from the expected "
                            f"{float(expected_seconds):.2f}s; transitions must preserve timeline length")
    if expected_aspect and width and height:
        wanted = _ratio(expected_aspect)
        actual = height / width if width else 0.0
        if wanted is None:
            warnings.append(f"unparseable expected aspect {expected_aspect!r}")
        elif abs(actual - wanted) > 0.02:
            failures.append(f"composition is {width}x{height} (ratio {actual:.3f}), "
                            f"expected {expected_aspect} ({wanted:.3f})")
    if letterbox_suspected:
        warnings.append("top and bottom bands are near-black in every sampled frame "
                        "(letterboxing or an off-screen scene); verify this is intentional")

    status = "FAIL" if failures else ("REVIEW" if warnings else "PASS")
    return _json_safe({
        "path": str(path),
        "status": status,
        "failures": failures,
        "warnings": warnings,
        "width": width, "height": height,
        "duration_seconds": duration, "expected_seconds": expected_seconds,
        "expected_aspect": expected_aspect, "expect_motion": expect_motion,
        "sampled_frames": len(frames), "sampled_seconds": round(sampled_seconds, 3),
        "black_frame_count": len(black_indexes), "black_fraction": round(black_fraction, 4),
        "flash_frame_count": len(flash_indexes), "flash_frame_indices": flash_indexes[:12],
        "flash_scan_frames_read": flash_frames, "flash_scan_error": flash_scan_error,
        "flash_scan_coverage": "native-rate 16x9 luma" if flash_frames else "unavailable",
        "longest_frozen_seconds": round(longest_frozen, 3),
        "static_fraction": round(static_fraction, 4),
        "changed_region_fraction": round(changed_region_fraction, 5),
        "net_change_fraction": round(net_change_fraction, 5),
        "peak_change_from_first_fraction": round(peak_first_delta_fraction, 5),
        "is_static": is_static,
        "step_pairs_changed": step_pairs_changed,
        "moving_frame_pairs": moving_pairs, "sampled_frame_pairs": len(moved_fractions),
        "mean_moved_pixel_fraction": round(mean_motion, 5),
        "mean_luma": round(sum(means) / len(means), 2) if means else None,
        "luma_min": round(min(means), 2) if means else None,
        "luma_max": round(max(means), 2) if means else None,
        "letterbox_suspected": letterbox_suspected,
        "thresholds": limits,
        "tools": tools_available(),
    })


def _ratio(aspect: str) -> float | None:
    """Accept "9:16", "16x9", "1.777" and return height/width."""
    text = str(aspect).strip().lower().replace("×", "x")
    if ":" in text or "x" in text:
        parts = re.split("[:x]", text)
        try:
            wide, tall = float(parts[0]), float(parts[1])
        except (ValueError, IndexError):
            return None
        return tall / wide if wide else None
    try:
        return 1.0 / float(text) if float(text) > 1 else float(text)
    except ValueError:
        return None


def require_render(path, **kwargs) -> dict:
    """inspect_render, raising on failure so a render cannot be published unchecked."""
    report = inspect_render(path, **kwargs)
    if report["status"] == "FAIL":
        raise ValueError("Rendered visual rejected: " + "; ".join(report["failures"])[:600])
    return report
