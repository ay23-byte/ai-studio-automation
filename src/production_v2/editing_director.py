"""Editing director review (mission §8.5).

Deterministic review of pacing, shot duration, camera movement, transitions
and variation over the actual script timeline. It never re-edits footage; it
flags mechanical monotony and distraction risks for the editorial pass, and
its evidence is retained with the run.
"""
from __future__ import annotations

from collections import Counter
from statistics import mean, pstdev

from .models import NarrationSegment, Script

# A shot shorter than this reads as a glitch; longer than this without a
# chapter break reads as a stall (applies to scene-level shots).
MIN_SHOT_SECONDS = 1.5
MAX_SHOT_SECONDS = 60.0
MONOPOLY_RATIO = 0.70  # one transition/camera dominating the cut


def review_script_editing(script: Script,
                          segments: list[NarrationSegment] | None = None) -> dict:
    """Review pacing, transitions, camera movement and variation (§8.5)."""
    issues: list[str] = []
    warnings: list[str] = []
    scenes = script.scenes
    durations = [float(scene.visual.duration) for scene in scenes]

    for scene, duration in zip(scenes, durations):
        if duration < MIN_SHOT_SECONDS:
            issues.append(
                f"{scene.id}: shot of {duration:.1f}s is below the "
                f"{MIN_SHOT_SECONDS}s readability floor")
        elif duration > MAX_SHOT_SECONDS:
            warnings.append(
                f"{scene.id}: shot of {duration:.1f}s exceeds "
                f"{MAX_SHOT_SECONDS}s without a chapter break")

    pacing = {
        "min": round(min(durations), 3) if durations else 0.0,
        "max": round(max(durations), 3) if durations else 0.0,
        "mean": round(mean(durations), 3) if durations else 0.0,
        "stdev": round(pstdev(durations), 3) if len(durations) > 1 else 0.0,
    }
    if len(durations) > 2 and pacing["stdev"] < 0.01:
        warnings.append(
            "every scene has the same duration; pacing has no variation")

    transitions = Counter(scene.transition for scene in scenes if scene.transition)
    cameras = Counter(scene.visual.camera_movement for scene in scenes
                      if scene.visual.camera_movement)
    if len(scenes) >= 3:
        for label, counter in (("transition", transitions),
                               ("camera movement", cameras)):
            if not counter:
                continue
            top, count = counter.most_common(1)[0]
            if count / len(scenes) >= MONOPOLY_RATIO:
                warnings.append(
                    f"{label} {top!r} covers {count}/{len(scenes)} scenes; "
                    f"vary the {label} to avoid a repetitive feel")

    audio_continuity = {}
    if segments:
        voices = sorted({segment.voice for segment in segments})
        audio_continuity = {"voices": voices}
        if len(voices) > 1:
            warnings.append(
                f"narration mixes {len(voices)} backends ({', '.join(voices)}); "
                "verify delivery consistency by ear")

    evidence = {
        "scene_count": len(scenes),
        "pacing": pacing,
        "transitions": dict(transitions),
        "cameras": dict(cameras),
        "audio": audio_continuity,
        "distinct_shot_durations": len(set(durations)),
    }
    verdict = "REVIEW" if (issues or warnings) else "PASS"
    return {"status": verdict, "issues": issues, "warnings": warnings,
            "evidence": evidence,
            "note": ("machine review of mechanical pacing only; human "
                     "editorial judgement decides colour, typography and "
                     "narrative flow")}
