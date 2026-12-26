"""Narration-driven element events: when each on-screen element is spoken.

The acceptance for studio animation is that visuals *explain* the narration
rather than decorate it. The measurable core of that contract: every on-screen
element that carries information (a chart label, a timeline event, an
infographic item) is bound to the narration words that explain it, so the
renderer can highlight/reveal it exactly when those words are spoken and the
independent sync QA can verify those onsets against sampled frames.

This module derives those events deterministically from a declarative scene
(its ``labels``) and the narration text the scene illustrates. It never
invents content: a label that is never spoken produces no event, and events
are plain declarative records (``label`` + ``word_index``) — never executable
content (same forbidden-key policy as the animation registry).
"""
from __future__ import annotations

import math

from src.code_video_sync_qa import tokens
from core.animation_registry import FORBIDDEN_SPEC_KEYS

MAX_EVENTS_PER_SCENE = 8
MAX_SCENE_NARRATION_WORDS = 600


def _word_tokens(word: str) -> frozenset[str]:
    return frozenset(tokens(word))


def declared_label_events(scene, narration) -> list[dict]:
    """Bind each spoken scene label to the first narration word index explaining it.

    ``scene`` must carry a bounded ``labels`` list; ``narration`` is the
    scene-local narration text (the words the scene illustrates). A label with
    no token overlap with the narration is not narrated → no event is declared
    for it (honest: an unspoken label cannot have a narration onset).
    """
    if not isinstance(scene, dict):
        raise ValueError("Expected a declarative scene dict")
    labels = scene.get("labels")
    if not isinstance(labels, list) or not 1 <= len(labels) <= 8:
        raise ValueError("Expected 1-8 scene labels")
    if any(not isinstance(label, str) or not label.strip() or len(label) > 80 for label in labels):
        raise ValueError("Invalid scene label")
    if len(set(labels)) != len(labels):
        raise ValueError("Scene labels must be unique")
    if not isinstance(narration, str) or not narration.strip() or len(narration) > 100000:
        raise ValueError("Invalid scene narration")
    words = narration.split()
    if not 1 <= len(words) <= MAX_SCENE_NARRATION_WORDS:
        raise ValueError("Scene narration exceeds the bounded word budget")
    word_token_sets = [_word_tokens(word) for word in words]
    events = []
    for label in labels:
        label_tokens = _word_tokens(label)
        if not label_tokens:
            continue
        for index, token_set in enumerate(word_token_sets):
            if token_set & label_tokens:
                events.append({"label": label, "word_index": index})
                break
    if len(events) > MAX_EVENTS_PER_SCENE:
        events = events[:MAX_EVENTS_PER_SCENE]
    return events


def validate_events(events) -> list[dict]:
    """Validate declarative sync events (caller- or renderer-supplied)."""
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_EVENTS_PER_SCENE:
        raise ValueError("Expected 1-8 declared sync events")
    validated = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Sync events must be dicts")
        if set(event) != {"label", "word_index"}:
            raise ValueError("Sync events carry exactly label and word_index")
        if FORBIDDEN_SPEC_KEYS & set(event):
            raise ValueError("Sync events must be declarative")
        label, index = event["label"], event["word_index"]
        if not isinstance(label, str) or not label.strip() or len(label) > 80:
            raise ValueError("Invalid sync-event label")
        if type(index) is not int or not 0 <= index < MAX_SCENE_NARRATION_WORDS:
            raise ValueError("Invalid sync-event word index")
        validated.append({"label": label, "word_index": index})
    if len({(row["label"], row["word_index"]) for row in validated}) != len(validated):
        raise ValueError("Duplicate sync events")
    return validated


def resolve_event_onsets(events, words) -> list[dict]:
    """Attach the narration onset time of each event from its word timing.

    ``words`` are scene-local records with ``start``/``end``/``text`` (seconds,
    the same bundle records the renderer consumes). Returns records
    ``{"label", "word_index", "word", "onset", "end"}`` sorted by onset — the
    QA-facing form of a declared event.
    """
    if not isinstance(words, list) or not 1 <= len(words) <= MAX_SCENE_NARRATION_WORDS:
        raise ValueError("Expected bounded scene-local word timings")
    for word in words:
        if not isinstance(word, dict) or not {"start", "end", "text"} <= set(word):
            raise ValueError("Invalid word timing record")
        start, end = word["start"], word["end"]
        if any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end)):
            raise ValueError("Invalid word timing")
        if not 0 <= start < end <= 1800:
            raise ValueError("Word timing out of range")
    resolved = []
    for event in validate_events(events):
        index = event["word_index"]
        if index >= len(words):
            raise ValueError("Sync event word index outside the scene narration")
        word = words[index]
        resolved.append({"label": event["label"], "word_index": index,
                         "word": str(word["text"])[:80],
                         "onset": float(word["start"]), "end": float(word["end"])})
    resolved.sort(key=lambda row: (row["onset"], row["word_index"]))
    return resolved
