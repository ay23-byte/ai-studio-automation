"""Original sound effects, made in code, and the track that places them in a film.

Every sound is synthesised here from sine waves and noise, so there is no recording to
license. Standard library only.
"""
from __future__ import annotations

import array
import math
import random
import re
import wave
from functools import lru_cache
from pathlib import Path

RATE = 48000
# name: (what it is for, seconds it starts before its cue, peak level relative to full scale)
PALETTE = {
    "hush": ("soft air release", .1, .10),
    "deep_hush": ("low passing air", .45, .18),
    "fast_tracker": ("three rapid tracking accents", .14, .13),
    "whoosh": ("a fast picture change", 0.25, 0.11),
    "riser": ("builds up to a reveal and stops on it", 1.4, 0.12),
    "impact": ("a reveal or a new chapter", 0.0, 0.24),
    "tick": ("a number, a date or a pin on a map", 0.0, 0.09),
    "shutter": ("a photograph or an archive picture", 0.0, 0.12),
    "paper": ("a document or a source page", 0.0, 0.10),
}
_MEANING = (
    ("fast_tracker", r"fast[- _]?track"), ("deep_hush", r"deep[- _]?hush"), ("hush", r"hush"),
    ("paper", r"paper|page|document|folder|dossier|file\b"), ("shutter", r"shutter|camera|photo|flash|slide"),
    ("riser", r"\brise|\brising|swell|build[- ]?up|tension"), ("impact", r"impact|boom|\bhit\b|thud|slam|sub[- ]?drop|bass drop"),
    ("tick", r"tick|click|clock|beep|type|\bpop\b|ping|blip"), ("whoosh", r"whoosh|swish|swoosh|sweep|transition"),
)


def sound_for(text) -> str | None:
    """The sound a written cue asks for, or ``None`` when the palette has nothing like it."""
    value = str(text or "").strip().lower()
    if value in PALETTE:
        return value
    return next((name for name, pattern in _MEANING if re.search(pattern, value)), None)


def _noise(count, seed, low, high):
    """Noise between two moving cut-off frequencies, given as functions of progress (0-1)."""
    source, slow, fast, rows = random.Random(seed), 0.0, 0.0, []
    for index in range(count):
        share = index / count
        value = source.uniform(-1.0, 1.0)
        fast += (1 - math.exp(-2 * math.pi * high(share) / RATE)) * (value - fast)
        slow += (1 - math.exp(-2 * math.pi * low(share) / RATE)) * (fast - slow)
        rows.append(fast - slow)
    return rows


@lru_cache(maxsize=None)
def samples(name: str) -> array.array:
    """16-bit mono samples of one sound."""
    peak = PALETTE[name][2]
    if name in {"hush", "deep_hush", "fast_tracker"}:
        count = int(RATE * {"hush": .48, "deep_hush": 1.25, "fast_tracker": .24}[name])
        low = 42 if name == "deep_hush" else 850
        noise = _noise(count, 23, lambda s: low, lambda s: low * (2 + 6 * (1-s)))
        slots = 3 if name == "fast_tracker" else 1
        rows = [v * math.sin(math.pi * slots * i/count)**4 * (1-i/count)
                for i, v in enumerate(noise)]
    elif name == "whoosh":
        count = int(0.6 * RATE)
        rows = _noise(count, 1, lambda s: 250 + 500 * s, lambda s: 900 + 3200 * math.sin(math.pi * s))
        rows = [value * math.sin(math.pi * index / count) ** 2 for index, value in enumerate(rows)]
    elif name == "riser":
        count = int(1.4 * RATE)
        air = _noise(count, 2, lambda s: 300 + 900 * s, lambda s: 700 + 5000 * s * s)
        rows = [(value * 1.6 + 0.35 * math.sin(2 * math.pi * (180 + 260 * index / count) * index / RATE))
                * (index / count) ** 2.2 for index, value in enumerate(air)]
        fade = int(0.02 * RATE)
        rows = [value * min(1.0, (count - index) / fade) for index, value in enumerate(rows)]
    elif name == "impact":
        count, phase, rows = int(1.1 * RATE), 0.0, []
        crack = _noise(count, 3, lambda s: 60, lambda s: 500)
        for index in range(count):
            time = index / RATE
            phase += 2 * math.pi * (42 + 75 * math.exp(-time * 14)) / RATE
            rows.append(math.sin(phase) * math.exp(-time * 4.2) * min(1.0, time / 0.004)
                        + crack[index] * 2.5 * math.exp(-time * 38))
    elif name == "tick":
        count = int(0.06 * RATE)
        rows = [(math.sin(2 * math.pi * 2100 * i / RATE) + 0.4 * math.sin(2 * math.pi * 4300 * i / RATE))
                * math.exp(-i / RATE * 110) * min(1.0, i / 24) for i in range(count)]
    elif name == "shutter":
        count = int(0.16 * RATE)
        air = _noise(count, 4, lambda s: 900, lambda s: 6500)
        rows = [value * (math.exp(-i / RATE * 130) + (0.8 * math.exp(-(i / RATE - 0.075) * 120)
                                                      if i / RATE >= 0.075 else 0.0)) for i, value in enumerate(air)]
    else:
        count, source, level, rows = int(0.42 * RATE), random.Random(5), 0.0, []
        air = _noise(count, 6, lambda s: 1400, lambda s: 6000)
        for index, value in enumerate(air):
            if index % 900 == 0:
                target = source.uniform(0.15, 1.0)
            level += (target - level) * 0.004
            rows.append(value * level * math.sin(math.pi * index / count) ** 0.7)
    scale = peak * 32767 / max(max(abs(value) for value in rows), 1e-9)
    return array.array("h", (int(value * scale) for value in rows))


def write_track(cues, seconds: float, path) -> Path:
    """One mono WAV, ``seconds`` long, with every ``(time, sound)`` cue in its place."""
    total = int(float(seconds) * RATE)
    placed = []
    for time, name in cues:
        first = int((float(time) - PALETTE[name][1]) * RATE)
        data = samples(name)
        if first < 0:
            data, first = data[-first:], 0
        if data and first < total:
            placed.append((first, data[:total - first]))
    path = Path(path)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        written, block, start = 0, array.array("h"), 0
        silence = bytes(2 * RATE)

        def flush():
            nonlocal written
            gap = start - written
            while gap > 0:
                out.writeframesraw(silence[:2 * min(gap, RATE)])
                gap -= RATE
            out.writeframesraw(block.tobytes())
            written = start + len(block)

        for first, data in sorted(placed, key=lambda row: row[0]):
            if block and first <= start + len(block):          # overlapping sounds are added together
                offset = first - start
                block.extend([0] * max(0, offset + len(data) - len(block)))
                for index, value in enumerate(data):
                    block[offset + index] = max(-32768, min(32767, block[offset + index] + value))
                continue
            if block:
                flush()
            start, block = first, array.array("h", data)
        if block:
            flush()
        start, block = total, array.array("h")
        flush()
    return path


def spaced(cues, quiet_seconds: float = 0.6, impact_seconds: float = 6.0) -> list[tuple[float, str]]:
    """Drop cues that crowd another one: effects mark moments, they are not a layer.

    A riser is over when its cue comes, so it may share that moment with the impact it leads to.
    """
    rows = sorted((float(time), name) for time, name in cues if name in PALETTE)
    risers = [row for row in rows if row[1] == "riser"]
    kept, last_impact = [], -1e9
    for time, name in (row for row in rows if row[1] != "riser"):
        if name == "impact" and time - last_impact < impact_seconds:
            continue
        if kept and time - kept[-1][0] < quiet_seconds:
            if name != "impact" or kept[-1][1] == "impact":
                continue
            kept.pop()                                         # the stronger cue keeps the moment
        if name == "impact":
            last_impact = time
        kept.append((round(time, 3), name))
    last_riser = -1e9
    for time, name in risers:
        if time - last_riser >= 15 and time >= 0.5:
            kept.append((round(time, 3), name))
            last_riser = time
    return sorted(kept)


def cues_for(request, start, duration):
    """Resolve sound names and offsets in seconds relative to the incoming shot."""
    cues = []
    for item in request if isinstance(request, list) else [request]:
        cue = item if isinstance(item, dict) else {"sound": item}
        name = sound_for(cue.get("sound"))
        offset = float(cue.get("offset", 0))
        if not 0 <= offset < duration:
            raise ValueError("Sound offset must fall inside its shot")
        if name:
            cues.append((start + offset, name))
    return cues
