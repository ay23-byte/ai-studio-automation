"""Resolve incoming transitions and track an opt-in target on the final crop."""
import json
import math
import re
from pathlib import Path

from core import ffmpeg_utils

TRANSITIONS = {
    "whip_pan": "smoothleft", "push_in": "zoomin", "lens_blur": "hblur",
    "iris": "circleopen", "swipe": "slideright", "wipe": "wipeleft",
    "dissolve": "dissolve", "fade": "fade", "dip_black": "fadeblack",
}


def track(path, box, duration):
    import cv2

    x, y, w, h = map(float, box)
    if not (0 <= x < x+w <= 1 and 0 <= y < y+h <= 1):
        raise ValueError("tracking.box must be normalized x,y,width,height inside the frame")
    cap = cv2.VideoCapture(str(path))
    points = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not 1 <= fps <= 120:
            raise ValueError("Unreadable tracking clip")
        for frame in range(math.ceil(duration * fps - 1e-6)):
            ok, image = cap.read()
            if not ok:
                raise ValueError(f"Tracking ended early at frame {frame}")
            ih, iw = image.shape[:2]
            scale = min(1, 800 / max(iw, ih))
            width, height = round(iw*scale), round(ih*scale)
            gray = cv2.cvtColor(cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA),
                                cv2.COLOR_BGR2GRAY)
            if not frame:
                left, top, bw, bh = map(round, (x*width, y*height, w*width, h*height))
                template = gray[top:top+bh, left:left+bw].copy()
                if min(bw, bh) < 8 or template.std() < 6:
                    raise ValueError("Select a larger, more detailed tracking target")
                score = 1.
            else:
                a, b = max(0, left-52), max(0, top-52)
                region = gray[b:top+bh+52, a:left+bw+52]
                match = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
                _, score, _, (dx, dy) = cv2.minMaxLoc(match)
                if not score >= .6:
                    raise ValueError(f"Tracking lost at frame {frame} of {path}")
                left, top = a+dx, b+dy
            points.append([round(frame/fps, 5), (left+bw/2)/width, (top+bh/2)/height, round(score, 4)])
    finally:
        cap.release()
    return points


def stamp(t):
    cs = round(t*100)
    return f"{cs//360000}:{cs//6000%60:02}:{cs//100%60:02}.{cs%100:02}"


def prepare(parts, durations, rows, defaults, folder, width, height):
    cuts = list(defaults)
    board, events, start = [], [], 0.
    size = round(min(width, height)*.034)
    for i, (clip, duration, row) in enumerate(zip(parts, durations, rows)):
        key = str(row.get("transition") or "").lower().replace(" ", "_")
        if i and key in TRANSITIONS:
            cuts[i-1] = TRANSITIONS[key]
        shot = dict(start=round(start, 4), duration=duration,
                    source=Path(str(row.get("path") or (row.get("_media") or {}).get("path") or clip)).name,
                    role=row.get("role") or row.get("visual_type") or row.get("provider"),
                    transition=cuts[i-1] if i else None, sfx=row.get("sfx") or [])
        target = row.get("tracking")
        if target:
            label = re.sub(r"[{}\\\x00-\x1f]", "", str(target.get("label") or "TARGET"))[:18]
            points = track(clip, target["box"], duration)
            shot["tracking"] = dict(label=label, box=target["box"], points=points)
            for j, (t, x, y, _) in enumerate(points):
                stop = points[j+1][0] if j+1 < len(points) else duration
                px = round(max(size*5, min(width-size*5, x*width)))
                py = round(y*height + (3 if y < .24 else -3)*size)
                events.append(f"Dialogue: 0,{stamp(start+t)},{stamp(start+stop)},Tag,,0,0,0,,"
                              f"{{\\an5\\pos({px},{py})}}{label}")
        board.append(shot)
        start += duration
    (folder/"edit_storyboard.json").write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf8")
    if not events:
        return cuts, ""
    overlay = folder/"track.ass"
    overlay.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Tag,DejaVu Sans,{size},&H0020F3FF,&H00000000,&H001E1310,&H00000000,-1,0,0,0,100,100,1,0,3,8,0,5,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" + "\n".join(events) + "\n", encoding="utf8")
    return cuts, ffmpeg_utils.subtitles_filter(overlay) + ","
