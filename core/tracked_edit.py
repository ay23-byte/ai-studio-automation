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


class _Similarity:
    """Estimate motion from first-frame features, with backward flow validation."""

    def __init__(self, image, rect):
        import cv2
        import numpy as np

        left, top, w, h = rect
        mask = np.zeros_like(image)
        mask[top:top+h, left:left+w] = 255
        corners = cv2.goodFeaturesToTrack(image, 120, .02, 4, mask=mask)
        if corners is None or len(corners) < 8:
            raise ValueError("Similarity tracking needs eight distinct corners")
        self.original = self.last = corners.reshape(-1, 2)
        self.count = len(self.last)
        self.previous = image
        self.center = np.array([left+w/2, top+h/2, 1.0])

    def step(self, image, frame):
        import cv2
        import numpy as np

        def lost():
            raise ValueError(f"Similarity tracking lost at frame {frame}")

        following, ok, error = cv2.calcOpticalFlowPyrLK(self.previous, image, self.last, None)
        if following is None:
            lost()
        reverse, valid, _ = cv2.calcOpticalFlowPyrLK(image, self.previous, following, None)
        if reverse is None:
            lost()
        keep = ((ok.ravel() == 1) & (valid.ravel() == 1) & (error.ravel() < 32)
                & (np.linalg.norm(reverse - self.last, axis=1) < 1.4))
        if keep.sum() < 6:
            lost()
        matrix, inliers = cv2.estimateAffinePartial2D(
            self.original[keep], following[keep], method=cv2.RANSAC, ransacReprojThreshold=2.5)
        if matrix is None or inliers.sum() < max(6, self.count*.25):
            lost()
        x, y = matrix @ self.center
        scale = math.hypot(matrix[0, 0], matrix[1, 0])
        if not (0 <= x < image.shape[1] and 0 <= y < image.shape[0] and .25 <= scale <= 4):
            lost()
        chosen = inliers.ravel() == 1
        self.original = self.original[keep][chosen]
        self.last = following[keep][chosen]
        self.previous = image
        angle = math.degrees(math.atan2(matrix[1, 0], matrix[0, 0]))
        return float(x), float(y), len(self.last)/self.count, scale, angle


def track(path, box, duration, *, mode="template"):
    if mode not in ("template", "similarity"):
        raise ValueError("Unknown tracking mode")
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
                if mode == "similarity":
                    tracker = _Similarity(gray, (left, top, bw, bh))
                score = 1.
                zoom, angle = 1., 0.
            elif mode == "similarity":
                cx, cy, score, zoom, angle = tracker.step(gray, frame)
            else:
                a, b = max(0, left-52), max(0, top-52)
                region = gray[b:top+bh+52, a:left+bw+52]
                match = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
                _, score, _, (dx, dy) = cv2.minMaxLoc(match)
                if not score >= .6:
                    raise ValueError(f"Tracking lost at frame {frame} of {path}")
                left, top = a+dx, b+dy
            if not frame or mode == "template":
                cx, cy = left+bw/2, top+bh/2
            point = [round(frame/fps, 5), cx/width, cy/height, round(score, 4)]
            if mode == "similarity":
                point.extend([round(zoom, 5), round(angle, 3)])
            points.append(point)
    finally:
        cap.release()
    return points


def keyframe_path(keys, duration):
    """Sample authored [seconds, x, y] positions with eased, bounded motion."""
    if not isinstance(keys, list) or not 2 <= len(keys) <= 120:
        raise ValueError("Provide 2 to 120 keyframes")
    values = []
    for row in keys:
        t, x, y = map(float, row)
        if not (0 <= t <= duration and 0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError("A keyframe lies outside its shot")
        if values and t <= values[-1][0]:
            raise ValueError("Keyframe times must increase")
        values.append((t, x, y))
    points, index = [], 0
    for frame in range(math.ceil(duration*30 - 1e-6)):
        time = frame/30
        while index < len(values)-2 and time >= values[index+1][0]:
            index += 1
        a, x0, y0 = values[index]
        b, x1, y1 = values[index+1]
        f = min(1., max(0., (time-a)/(b-a)))
        ease = f*f*(3-2*f)
        points.append([round(time, 5), x0+(x1-x0)*ease, y0+(y1-y0)*ease, None])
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
            mode = target.get("mode", "template")
            if mode == "keyframes":
                points = keyframe_path(target["keys"], duration)
            else:
                points = track(clip, target["box"], duration, mode=mode)
            shot["tracking"] = dict(label=label, box=target.get("box"), mode=mode, points=points)
            for j, (t, x, y, _, *transform) in enumerate(points):
                stop = points[j+1][0] if j+1 < len(points) else duration
                px = round(max(size*5, min(width-size*5, x*width)))
                offset = 0 if mode == "keyframes" else 3*size
                if transform:
                    zoom, angle = transform
                    bw, bh = target["box"][2:]
                    theta = math.radians(angle)
                    extent = abs(math.sin(theta)*bw*width) + abs(math.cos(theta)*bh*height)
                    offset = max(offset, .5*zoom*extent + size)
                py = y*height - offset
                if py < size:
                    py = y*height + offset
                py = round(max(size, min(height-size, py)))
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
