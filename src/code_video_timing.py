"""Strict narration cue alignment for declarative motion scenes.

Cue boundaries are supplied by a trusted alignment step, not invented by
the renderer. Quantize absolute boundaries once to avoid accumulated drift.
"""
import math
from core.code_video_v3 import validate


def plan_cues(scenes, duration, cues, fps=24):
    if type(fps) is not int or fps != 24:
        raise ValueError("The motion renderer requires 24 fps")
    if type(duration) not in (int, float) or not math.isfinite(duration) or not 1 <= duration <= 1800:
        raise ValueError("Invalid narration duration")
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 1800:
        raise ValueError("Invalid scene count")
    if not isinstance(cues, list) or len(cues) != len(scenes):
        raise ValueError("Exactly one narration cue per scene is required")
    total = round(duration * fps)
    previous = 0
    previous_time = 0.0
    result = []
    for index, (scene, cue) in enumerate(zip(scenes, cues)):
        validate(scene)
        if not isinstance(cue, dict) or set(cue) != {"start", "end"}:
            raise ValueError("Cue must contain exactly start and end")
        start, end = cue["start"], cue["end"]
        if any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end)):
            raise ValueError("Invalid cue timestamp")
        if start < 0 or end <= start or abs(start - previous_time) > 1e-6:
            raise ValueError("Cues must be contiguous, ordered and non-overlapping")
        if end > duration + 1e-6:
            raise ValueError("Cue exceeds narration duration")
        first, last = round(start * fps), round(end * fps)
        if first != previous or not fps <= last - first <= 60 * fps:
            raise ValueError("Cue frame span must be contiguous and 1–60 seconds")
        result.append(dict(scene, seconds=(last-first)/fps))
        previous, previous_time = last, end
    if previous != total or abs(previous_time-duration) > 1e-6:
        raise ValueError("Cues must cover the complete narration")
    return result
