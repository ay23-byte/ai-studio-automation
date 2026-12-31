"""Offline channel preferences. Only reviewed pronunciations affect speech."""
from pathlib import Path
import json
import math
import os
import statistics

ROOT = Path(__file__).resolve().parents[1] / "config"


def memory(language):
    path = Path(os.getenv("STUDIO_PRONUNCIATIONS") or ROOT / "pronunciation_memory.json")
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, dict) or set(entries) - {"english", "hindi", "hinglish"}:
        raise ValueError("Invalid pronunciation memory")
    words = entries.get(language, {})
    if not isinstance(words, dict):
        raise ValueError("Expected a pronunciation dictionary")
    for original, spoken in words.items():
        if not all(isinstance(s, str) and s.strip() == s and 0 < len(s) <= 100
                   and not any(c.isdecimal() or not c.isprintable() for c in s)
                   for s in (original, spoken)):
            raise ValueError("Pronunciation memory must contain words without numbers")
    return words


def retention_profile(videos):
    """Aggregate first-party fractional retention curves into ten timeline bins."""
    curves = {}
    for video in videos:
        key = video["id"]
        values = video["retention"]
        if not isinstance(key, str) or not key.strip() or key in curves:
            raise ValueError("Expected a unique video identifier")
        if not isinstance(values, list) or len(values) < 11 or not all(
                type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 5 for v in values):
            raise ValueError("Expected evenly sampled retention ratios including both endpoints")
        curves[key] = [values[round(i*(len(values)-1)/10)] for i in range(11)]
    drops = [round(statistics.median(row[i] - row[i+1] for row in curves.values()), 4)
             for i in range(10)] if len(curves) >= 3 else []
    return {"video_count": len(curves), "median_drop": drops}


def pacing(kind):
    path = Path(os.getenv("STUDIO_RETENTION_PROFILE") or ROOT / "retention_feedback.json")
    if not path.exists():
        return []
    profile = json.loads(path.read_text(encoding="utf-8")).get(kind, {})
    drops = profile.get("median_drop", [])
    if profile.get("video_count", 0) < 3:
        return []
    if len(drops) != 10 or not all(type(x) in (int, float) and math.isfinite(x) for x in drops):
        raise ValueError("Invalid audience retention profile")
    return [i for i, drop in enumerate(drops) if drop >= .08]


def direct(edit, picture, text, index, start, duration, total, weak):
    """Keep timing fixed. Change only the framing of unprotected pictures."""
    if picture not in {"still", "clip"} or duration < 1 or total <= 0:
        return edit
    emphasis = int(10 * start / total) in weak
    question = "?" in text or "？" in text
    if not edit and picture == "still" and (emphasis or question):
        edit = [{"offset": 0., "duration": round(duration, 3), "framing": "wide"}]
    if not edit:
        return edit
    if emphasis or question:
        name = "push_in" if picture == "still" else "punch_in"
    elif picture == "still" and len(edit) >= 2 and duration >= 3:
        name = "drift_right" if index % 2 else "drift_left"
    else:
        return edit
    if edit[0]["framing"] != "parallax" and (len(edit) < 2 or edit[1]["framing"] != name):
        edit[0] = dict(edit[0], framing=name)
    return edit
