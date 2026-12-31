"""Deterministic FFmpeg motion profiles driven by the free Cinema Studio shot plan."""
from __future__ import annotations

MOVEMENTS = {"locked", "slow_push_in", "slow_pull_out", "tracking", "pan", "tilt", "crane", "handheld", "aerial"}

def movement_for(settings: dict | None, index: int = 0) -> str:
    value = str((settings or {}).get("movement") or "").strip().lower()
    return value if value in MOVEMENTS else ("slow_push_in" if index % 2 == 0 else "tracking")

def _smooth_progress(expression: str) -> str:
    """Cubic smoothstep: calm starts/stops, zero velocity at both endpoints."""
    p = f"clip({expression},0,1)"
    return f"({p}*{p}*(3-2*{p}))"


def still_motion_parameters(settings: dict | None, index: int, frames: int):
    """Return zoom, x and y expressions for FFmpeg zoompan."""
    if (settings or {}).get("edit"):
        return edited_motion(settings["edit"], still=True)
    movement = movement_for(settings, index)
    progress = _smooth_progress(f"on/{max(int(frames)-1, 1)}")
    center_x, center_y = "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
    if movement == "locked": return "1.0", center_x, center_y
    if movement == "slow_pull_out": return f"1.055-0.055*{progress}", center_x, center_y
    if movement in {"pan", "tracking", "aerial"}:
        x = f"(iw-iw/zoom)*{progress}" if index % 2 == 0 else f"(iw-iw/zoom)*(1-{progress})"
        return "1.055", x, center_y
    if movement == "tilt":
        y = f"(ih-ih/zoom)*{progress}" if index % 2 == 0 else f"(ih-ih/zoom)*(1-{progress})"
        return "1.055", center_x, y
    if movement == "crane": return f"1.0+0.035*{progress}", center_x, f"(ih-ih/zoom)*(0.25+0.5*{progress})"
    if movement == "handheld": return "1.045", f"{center_x}+2*sin(on/13)", f"{center_y}+2*cos(on/17)"
    return f"1.0+0.055*{progress}", center_x, center_y

def video_crop_expressions(settings: dict | None, index: int, duration: float, max_x: int, max_y: int):
    """Return bounded crop x/y expressions for subtle movement in video B-roll."""
    movement = movement_for(settings, index)
    progress = _smooth_progress(f"t/{max(float(duration), 0.1):.3f}")
    cx, cy = f"{max_x}/2", f"{max_y}/2"
    if movement == "locked": return cx, cy
    if movement in {"pan", "tracking", "aerial"}:
        return (f"{max_x}*{progress}" if index % 2 == 0 else f"{max_x}*(1-{progress})"), cy
    if movement == "tilt":
        return cx, (f"{max_y}*{progress}" if index % 2 == 0 else f"{max_y}*(1-{progress})")
    if movement == "crane": return cx, f"{max_y}*(0.25+0.5*{progress})"
    if movement == "handheld": return f"{cx}+{min(2, max_x/2)}*sin(t*1.7)", f"{cy}+{min(2, max_y/2)}*cos(t*1.3)"
    direction = "1" if movement == "slow_push_in" else "-1"
    return f"{cx}+({max_x}*0.12*{progress}*{direction})", f"{cy}-({max_y}*0.08*{progress}*{direction})"


# --------------------------------------------------------------------------- cuts inside a shot
# ``core.edit_rhythm.edit_list`` divides a long shot into pieces and names a framing for each.
# Here a framing becomes numbers: zoom at the start and end of the piece, then where the view
# sits in the space the zoom leaves free (0 = left or top, 1 = right or bottom): x at the start,
# x at the end, y.
FRAMES_PER_SECOND = 30
_FRAMING = {
    "drift_left": (1.08, 1.13, .78, .22, .45),
    "drift_right": (1.08, 1.13, .22, .78, .45),
    # Close framings sit above the middle, where the eyes of a person in the picture are,
    # but the window top stays within about 3% of the frame height: y*(1-1/zoom) is the
    # share of the top that is cropped away, and a head near the top must keep its cap.
    "wide": (1.0, 1.03, .5, .5, .5), "push_in": (1.0, 1.10, .5, .5, .4), "pull_out": (1.12, 1.0, .5, .5, .45),
    "punch_in": (1.33, 1.36, .5, .5, .12), "tight": (1.72, 1.76, .5, .5, .08),
    "detail_left": (1.48, 1.48, .04, .14, .3), "detail_right": (1.48, 1.48, .96, .86, .3),
    "page": (1.0, 1.0, .5, .5, 0.0), "page_detail": (1.0, 1.28, .5, .5, .2),
    # Fallback only: a parallax piece is rendered as a depth move by the editors
    # (core.parallax). If that is unavailable the zoompan slowly pushes in.
    "parallax": (1.02, 1.16, .5, .5, .38),
}


def piece_frames(edit) -> list[int]:
    """Last frame (exclusive) of every piece. Rounded from running times, so no error adds up."""
    return [int(round((float(row["offset"]) + float(row["duration"])) * FRAMES_PER_SECOND)) for row in edit]


def edited_motion(edit, *, still: bool):
    """zoompan expressions ``z, x, y`` that change framing at every cut of ``edit``.

    A still gets a slow move inside each piece. Footage already moves, so its framing is held:
    zoompan works in whole pixels and a slow zoom over video would tremble.
    """
    zooms, horizontal, vertical, first = [], [], [], 0
    for row, last in zip(edit, piece_frames(edit)):
        z0, z1, x0, x1, y = _FRAMING.get(row.get("framing"), _FRAMING["wide"])
        if not still:
            z1, x1 = z0, x0
        share = _smooth_progress(f"(on-{first})/{max(last - first - 1, 1)}")
        zooms.append(f"{z0}" if z1 == z0 else f"{z0}+({z1 - z0:.4f})*{share}")
        horizontal.append(f"{x0}" if x1 == x0 else f"{x0}+({x1 - x0:.4f})*{share}")
        vertical.append(f"{y}")
        first = last

    def choose(values):
        expression = values[-1]
        for value, last in reversed(list(zip(values[:-1], piece_frames(edit)))):
            expression = f"if(lt(on,{last}),{value},{expression})"
        return expression

    return (choose(zooms), f"(iw-iw/zoom)*({choose(horizontal)})", f"(ih-ih/zoom)*({choose(vertical)})")


def edited_clip_filter(edit, width: int, height: int) -> str:
    """Filter for footage that is cut into pieces: fill the frame, then one framing per piece.

    The working canvas is a third larger than the output, so a punch-in on footage of higher
    resolution keeps its detail.
    """
    canvas_w, canvas_h = width * 4 // 3 // 2 * 2, height * 4 // 3 // 2 * 2
    z, x, y = edited_motion(edit, still=False)
    return (f"scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={canvas_w}:{canvas_h},fps={FRAMES_PER_SECOND},"
            f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={width}x{height}:fps={FRAMES_PER_SECOND},setsar=1")
