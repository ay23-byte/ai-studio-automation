"""Convert observed word boundaries to contiguous motion scene cues.

No estimated word timestamps are accepted as measured speech evidence.
The caller supplies word events from an alignment or TTS provider and
explicit scene grouping by word index.
"""
import math
from src.code_video_timing import plan_cues


def edge_word_events(events):
    """Normalize Edge TTS WordBoundary events (100 ns ticks)."""
    words = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Invalid speech event")
        if event.get("type") != "WordBoundary":
            continue
        offset, length = event.get("offset"), event.get("duration")
        if type(offset) is not int or type(length) is not int or offset < 0 or length <= 0:
            raise ValueError("Invalid speech event timing")
        words.append({"start": offset / 10000000,
                      "end": (offset + length) / 10000000,
                      "text": event.get("text")})
        if len(words) > 100000:
            raise ValueError("Too many word events")
    if not words:
        raise ValueError("No observed word boundary events")
    return words


def word_cues(scenes, duration, words, scene_word_counts):
    """Allocate silence between groups to the preceding scene."""
    if type(duration) not in (int, float) or not math.isfinite(duration) or not 1 <= duration <= 1800:
        raise ValueError("Invalid narration duration")
    if not isinstance(words, list) or not 1 <= len(words) <= 100000:
        raise ValueError("Observed words required")
    previous = 0.0
    for word in words:
        if not isinstance(word, dict) or set(word) != {"start", "end", "text"}:
            raise ValueError("Invalid word record")
        start, end = word["start"], word["end"]
        if any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end)):
            raise ValueError("Invalid word timestamp")
        if start < previous or end <= start or end > duration:
            raise ValueError("Overlapping or out-of-range word")
        if not isinstance(word["text"], str) or not word["text"].strip() or len(word["text"]) > 200:
            raise ValueError("Invalid word text")
        previous = end
    if not isinstance(scenes, list) or not isinstance(scene_word_counts, list) or len(scene_word_counts) != len(scenes):
        raise ValueError("One word count per scene required")
    if any(type(n) is not int or n <= 0 for n in scene_word_counts) or sum(scene_word_counts) != len(words):
        raise ValueError("Scene groups must partition all observed words")
    cues, cursor, start = [], 0, 0.0
    for count in scene_word_counts:
        cursor += count
        end = words[cursor]["start"] if cursor < len(words) else duration
        cues.append({"start": start, "end": end})
        start = end
    plan_cues(scenes, duration, cues)
    return cues
