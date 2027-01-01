"""One timing model for the script package, the renderer and the retention audit.

The pacing numbers of the master production framework live here once. The package writes
its timecodes with them, the pipeline plans its cuts with them, and the audit judges the
result with them, so the written script cannot promise a rhythm the film does not have.

Everything here is deterministic and offline. Word times are measured from the phrase
timings of the narration when it exists, and estimated from a speaking rate before that.
"""
from __future__ import annotations

import math
import os
import re

SHORT = "standard_short"
DOCUMENTARY = "documentary"
SHORT_SECONDS = (15, 90)
DOCUMENTARY_MINUTES = (8, 30)

RULES = {
    SHORT: {
        "hook_seconds": 3.0, "rehook_seconds": (8.0, 12.0), "hold_seconds": (1.0, 2.0),
        "pause_seconds": (0.5, 1.0), "pause_default": 0.7, "max_pauses": 2, "words_between_pauses": 8,
        "words_per_second": (2.5, 3.0),
    },
    DOCUMENTARY: {
        "hook_seconds": 15.0, "rehook_seconds": (60.0, 90.0), "hold_seconds": (3.0, 5.0),
        "pause_seconds": (2.0, 3.0), "pause_default": 2.2, "max_pauses": 12, "words_between_pauses": 70,
        "words_per_second": (2.25, 2.75),
    },
}
_HOLD_ENV = {SHORT: "SHORTS_MAX_VISUAL_HOLD_SECONDS", DOCUMENTARY: "LONGFORM_MAX_VISUAL_HOLD_SECONDS"}
_UNITS = {SHORT: ("scenes", "say"), DOCUMENTARY: ("sections", "narration")}

# The voice stage can only pause between sentences, and it splits sentences at these marks.
_SENTENCE_END = re.compile(r"[.!?\u0964]$")
_CLAUSE_END = re.compile(r"[.,;:!?\u0964\u2014\u2013\u2026]['\"\u2019\u201d)\]]*$")
TOLERANCE = 0.05


def _number(value, default=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def hold_limits(kind: str) -> tuple[float, float]:
    """Shortest and longest seconds one picture may hold. ``(0, 0)`` turns extra cuts off.

    ``SHORTS_MAX_VISUAL_HOLD_SECONDS`` (2) and ``LONGFORM_MAX_VISUAL_HOLD_SECONDS`` (5) set the
    longest hold. The shortest is at most half of it, because a stretch just over the limit
    can only be divided into two pieces of about half that length.
    """
    shortest, longest = RULES[kind]["hold_seconds"]
    value = _number(os.getenv(_HOLD_ENV[kind], ""), longest)
    if value <= 0:
        return 0.0, 0.0
    value = min(max(value, shortest), 12.0)
    return min(shortest, value / 2.0), value


def format_time(seconds: float, *, tenths: bool = False) -> str:
    """``75.4`` -> ``1:15`` (or ``1:15.4``), the timecode style of the script tables."""
    value = max(0.0, float(seconds))
    if tenths:
        value = round(value, 1)
        return f"{int(value // 60)}:{value % 60:04.1f}"
    whole = int(value + 0.5)
    return f"{whole // 60}:{whole % 60:02d}"


def unit_texts(script: dict, kind: str) -> list[str]:
    key, field = _UNITS[kind]
    return [str(unit.get(field) or "") for unit in (script.get(key) or []) if isinstance(unit, dict)]


def _key(word: str) -> str:
    return re.sub(r"^\W+|\W+$", "", str(word).casefold())


def locate(words: list[str], phrase: str, start: int = 0) -> tuple[int, int] | None:
    """First and last word index of ``phrase`` in ``words``, ignoring case and punctuation."""
    wanted = [_key(word) for word in str(phrase or "").split()]
    wanted = [word for word in wanted if word]
    if not wanted:
        return None
    spoken = [(_key(word), index) for index, word in enumerate(words)]
    spoken = [row for row in spoken if row[0]]
    for position in range(len(spoken) - len(wanted) + 1):
        if spoken[position][1] < start:
            continue
        if all(spoken[position + step][0] == word for step, word in enumerate(wanted)):
            return spoken[position][1], spoken[position + len(wanted) - 1][1]
    return None


class WordClock:
    """Start and end time of every spoken word."""

    def __init__(self, starts, ends, total):
        self.starts, self.ends, self.total = list(starts), list(ends), float(total)

    def __len__(self):
        return len(self.starts)

    @staticmethod
    def _spread(words, start, end):
        """Divide a span by word length: "infrastructure" takes longer to say than "a"."""
        weights = [len(word) + 1.0 for word in words]
        scale = (end - start) / sum(weights)
        rows, cursor = [], start
        for weight in weights:
            rows.append((cursor, cursor + weight * scale))
            cursor += weight * scale
        return rows

    @classmethod
    def measured(cls, timings, total) -> "WordClock":
        """From the ``(start, end, text)`` phrase timings of the synthesised narration."""
        rows = []
        for start, end, text in timings or []:
            words = str(text).split()
            if words and float(end) > float(start):
                rows.extend(cls._spread(words, float(start), float(end)))
        return cls([row[0] for row in rows], [row[1] for row in rows], total)

    @classmethod
    def estimated(cls, words, words_per_second: float, pauses=()) -> "WordClock":
        """Before narration exists: an even speaking rate plus the authored pauses."""
        words = list(words)
        if not words:
            return cls([], [], 0.0)
        rows = cls._spread(words, 0.0, len(words) / float(words_per_second))
        starts, ends, shift = [], [], 0.0
        after = {int(row["after_word"]): float(row["seconds"]) for row in pauses}
        for index, (start, end) in enumerate(rows):
            shift += after.get(index, 0.0)
            starts.append(start + shift)
            ends.append(end + shift)
        return cls(starts, ends, ends[-1])

    def fit(self, count: int) -> "WordClock":
        """The same clock for ``count`` words, when the voice stage tokenised the text differently."""
        if count == len(self) or not len(self) or count <= 0:
            return self
        rows = [min(len(self) - 1, int(index * len(self) / count)) for index in range(count)]
        return WordClock([self.starts[row] for row in rows], [self.ends[row] for row in rows], self.total)

    def start_of(self, index: int) -> float:
        return self.starts[index] if 0 <= index < len(self) else (0.0 if index < 0 else self.total)

    def end_of(self, index: int) -> float:
        return self.ends[index] if 0 <= index < len(self) else (0.0 if index < 0 else self.total)

    def index_at(self, seconds: float) -> int:
        """The word being spoken, or the next one to be spoken, at a time."""
        for index, end in enumerate(self.ends):
            if seconds < end:
                return index
        return len(self)


# --------------------------------------------------------------------------- authored pauses

def _pause_requests(unit: dict, kind: str) -> list[tuple[str | None, object]]:
    if kind == SHORT:
        return [(None, unit.get("beat_after"))] if unit.get("beat_after") else []
    direction = unit.get("direction") if isinstance(unit.get("direction"), dict) else {}
    reveals = direction.get("reveals")
    return [(line, None) for line in reveals[:2] if isinstance(line, str)] if isinstance(reveals, list) else []


def authored_pauses(script: dict, kind: str) -> list[dict]:
    """The silences the script asks for: a beat at a Short's reveal, a breath after a documentary's.

    Only the end of a sentence can carry one, and only when it is not the end of the film.
    The spoken words are not changed. The same script always gives the same pauses, so the
    review package can rebuild the phrase division it has to verify.
    """
    key, field = _UNITS[kind]
    rules = RULES[kind]
    rows, offset = [], 0
    for index, unit in enumerate(script.get(key) or [] if isinstance(script, dict) else []):
        if not isinstance(unit, dict):
            continue
        words = str(unit.get(field) or "").split()
        for phrase, seconds in _pause_requests(unit, kind):
            found = (0, len(words) - 1) if phrase is None else locate(words, phrase)
            if not words or found is None or not _SENTENCE_END.search(words[found[1]]):
                continue
            low, high = rules["pause_seconds"]
            wanted = rules["pause_default"] if isinstance(seconds, bool) else _number(seconds, rules["pause_default"])
            rows.append({"after_word": offset + found[1] + 1, "seconds": round(min(max(wanted, low), high), 2),
                         "unit": index, "after": " ".join(words[max(found[0], found[1] - 11):found[1] + 1])})
        offset += len(words)
    kept = []
    for row in sorted(rows, key=lambda item: item["after_word"]):
        previous = kept[-1]["after_word"] if kept else -10**6
        if row["after_word"] < offset and row["after_word"] - previous >= rules["words_between_pauses"]:
            kept.append(row)
    return kept[:rules["max_pauses"]]


def voice_breaks(script: dict, kind: str) -> dict[int, float]:
    """``{words spoken before the pause: seconds}``, the form the voice stage takes."""
    return {row["after_word"]: row["seconds"] for row in authored_pauses(script, kind)}


def pause_windows(clock: WordClock, pauses) -> list[tuple[float, float]]:
    """When each authored pause is silent on the narration track."""
    windows = []
    for row in pauses:
        start, end = clock.end_of(row["after_word"] - 1), clock.start_of(row["after_word"])
        if end - start > 0.2:
            windows.append((start, end))
    return windows


# --------------------------------------------------------------------------- cuts

def cut_candidates(words, clock: WordClock) -> list[tuple[float, bool]]:
    """Every word start, and whether a clause begins there (the natural place to cut)."""
    return [(clock.start_of(index), bool(index and _CLAUSE_END.search(words[index - 1])))
            for index in range(1, min(len(words), len(clock)))]


def plan_cuts(start: float, end: float, limits, candidates=(), silences=()) -> list[float]:
    """Times inside ``(start, end)`` where the picture must change.

    No piece is longer than ``limits[1]``. Cuts land on a word, preferably where a clause
    begins, so the picture moves with the voice. A silence is never cut through: the picture
    changes when it starts and then holds, which is what lets a reveal land.
    """
    shortest, longest = limits
    if longest <= 0 or end - start <= longest + TOLERANCE:
        return []
    edges = [start]
    for low, high in sorted(silences):
        for edge in (low, high):
            if edge - edges[-1] >= shortest * 0.8 and end - edge >= shortest * 0.8:
                edges.append(edge)
    edges.append(end)
    quiet = [(low - 0.01, high + 0.01) for low, high in silences]
    cuts = list(edges[1:-1])
    for low, high in zip(edges, edges[1:]):
        if any(a <= low and high <= b for a, b in quiet):
            continue
        cursor = low
        while high - cursor > longest + TOLERANCE:
            pieces = math.ceil((high - cursor - TOLERANCE) / longest)
            ideal = (high - cursor) / pieces
            earliest = cursor + max(shortest, high - cursor - (pieces - 1) * longest)
            latest = min(cursor + longest, high - (pieces - 1) * shortest)
            choice, cost = min(cursor + longest, max(cursor + ideal, earliest)), None
            for time, clause in candidates:
                if earliest - 1e-6 <= time <= latest + 1e-6:
                    price = abs(time - (cursor + ideal)) - (0.35 * ideal if clause else 0.0)
                    if cost is None or price < cost:
                        choice, cost = time, price
            cuts.append(choice)
            cursor = choice
    return sorted({round(value, 3) for value in cuts if start < value < end})


# What each piece of one picture shows. Most patterns open on the full view, so a new picture is
# understood before the edit moves in. Neighbours always differ clearly in size: two framings of
# nearly the same size look like a mistake, not like a cut (tests/test_edit_rhythm.py checks it).
FRAMINGS = {
    "wide": "full view", "push_in": "slow push toward the subject", "punch_in": "punch-in on the subject",
    "tight": "tight detail", "detail_left": "angle change, left detail", "detail_right": "angle change, right detail",
    "pull_out": "pull back to the full view", "parallax": "2.5D parallax move",
    "page": "full source page", "page_detail": "push to the passage",
}
_STILL_PATTERNS = (("wide", "punch_in", "tight", "pull_out", "detail_right"),
                   ("push_in", "detail_left", "wide", "punch_in", "tight"),
                   ("wide", "detail_right", "push_in", "tight", "pull_out", "punch_in"))
_CLIP_PATTERNS = (("wide", "punch_in", "wide", "detail_right"),
                  ("wide", "detail_left", "wide", "punch_in"),
                  ("punch_in", "wide", "detail_right", "wide", "detail_left", "wide"))
PRESENTER_PATTERN = ("wide", "punch_in")
PAGE_PATTERN = ("page", "page_detail")


def segment_edit(start: float, end: float, index: int, picture: str, limits, candidates=(), silences=()) -> list[dict]:
    """How one segment is cut. ``picture``: still, clip, page, presenter or graphic.

    A graphic is never cropped: its text would be cut off. It changes by its own animation.
    An empty list means the segment is short enough to keep one framing.
    """
    if picture == "graphic":
        return []
    cuts = plan_cuts(start, end, limits, candidates, silences)
    pattern = {"presenter": PRESENTER_PATTERN, "page": PAGE_PATTERN}.get(picture)
    return edit_list(start, end, cuts, index, still=picture in {"still", "page"}, pattern=pattern) if cuts else []


_LITTLE_WORDS = set("""a an and are as at be been but by for from had has have he her his how i if in into is it its
    just more most no not of on or our out she so than that the their them then there these they this those to up us
    was we were what when where which who why will with would you your""".split())


def accent_words(words: list[str], wanted: str = "") -> set[int]:
    """Which caption words carry the accent colour: the scripted word, else a number, else the longest."""
    found = locate(words, wanted)
    if found and found[1] - found[0] < 3:
        return set(range(found[0], found[1] + 1))
    numbers = [index for index, word in enumerate(words) if re.search(r"\d", word)]
    if numbers:
        return {numbers[0]}
    longest = max(((len(_key(word)), -index) for index, word in enumerate(words)
                   if _key(word) not in _LITTLE_WORDS and len(_key(word)) >= 4), default=None)
    return {-longest[1]} if longest else set()


def with_parallax(edit, duration: float) -> list[dict]:
    """Mark one piece of a still's edit for the 2.5D depth move.

    The editors render the whole segment as a depth move when any piece is
    marked, so the mark goes on the middle piece (the sole piece if the shot
    was too short to cut). Shots under three seconds keep their reframing:
    a depth move needs room to travel.
    """
    rows = [dict(row) for row in edit or []]
    if float(duration) < 3.0:
        return rows
    if not rows:
        return [{"offset": 0.0, "duration": round(float(duration), 3), "framing": "parallax"}]
    rows[len(rows) // 2]["framing"] = "parallax"
    return rows


def edit_list(start: float, end: float, cuts, index: int, *, still: bool, pattern=None) -> list[dict]:
    """The pieces of one segment: offset inside it, duration and framing."""
    edges = [start, *cuts, end]
    names = pattern or (_STILL_PATTERNS if still else _CLIP_PATTERNS)[index % 3]
    rows, previous = [], None
    for number, (low, high) in enumerate(zip(edges, edges[1:])):
        name = names[number % len(names)]
        if name == previous:
            name = names[(number + 1) % len(names)]
        rows.append({"offset": round(low - start, 3), "duration": round(high - low, 3), "framing": name})
        previous = name
    return rows


# --------------------------------------------------------------------------- audit

def held_too_long(changes, total: float, longest: float, slack: float = 0.35) -> list[dict]:
    """Every stretch without a visual change that is longer than the limit."""
    edges = sorted({0.0, *(float(value) for value in changes if 0 < float(value) < total), float(total)})
    return [{"start": round(low, 2), "end": round(high, 2), "seconds": round(high - low, 2)}
            for low, high in zip(edges, edges[1:]) if high - low > longest + slack]


def rehook_gaps(times, total: float, longest: float) -> list[dict]:
    """Stretches in which nothing re-opens the viewer's curiosity for longer than the limit."""
    edges = [0.0, *sorted(float(value) for value in times), float(total)]
    return [{"start": round(low, 1), "end": round(high, 1), "seconds": round(high - low, 1)}
            for low, high in zip(edges, edges[1:]) if high - low > longest]


def retention_audit(kind: str, timeline: dict) -> list[dict]:
    """Judge a planned or finished timeline. Rows are ``check, target, result, status``.

    ``status`` is ``PASS``, ``FIX`` (outside the target) or ``OPEN`` (a person must act).
    ``timeline`` holds seconds: ``total``, ``changes``, ``hook_end``, ``rehooks``, ``pauses``;
    plus ``words``, ``requested_seconds``, ``loops``, ``reveals``, ``flags`` and ``cliches``.
    """
    rules, total = RULES[kind], float(timeline.get("total") or 0)
    rows = []

    def add(check, target, result, ok, *, open_item=False):
        rows.append({"check": check, "target": target, "result": result,
                     "status": "OPEN" if open_item else ("PASS" if ok else "FIX")})

    spoken = [(low, high) for low, high in timeline.get("pauses") or []]
    hook = _number(timeline.get("hook_end"))
    add("Hook", f"lands within {rules['hook_seconds']:.0f} s", "no hook found" if hook is None else f"{hook:.1f} s",
        hook is not None and hook <= rules["hook_seconds"] + 0.25)

    low, high = rules["rehook_seconds"]
    times = [float(value) for value in timeline.get("rehooks") or []]
    gaps = rehook_gaps(times, total, high * 1.08)
    result = ", ".join(format_time(value) for value in times) or "none"
    if gaps:
        result += "; too long without one: " + ", ".join(
            f"{format_time(gap['start'])}-{format_time(gap['end'])}" for gap in gaps[:6])
    add("Re-hooks", f"every {low:.0f}-{high:.0f} s", result, not gaps and (bool(times) or total <= high))

    longest = rules["hold_seconds"][1]
    held = held_too_long(timeline.get("changes") or [], total, longest)
    # Silence the script asked for is allowed to hold the picture: judge the
    # spoken stretch only, so a reveal beat plus its pause is not a violation.
    def _spoken_seconds(gap):
        overlap = sum(max(0.0, min(gap["end"], b) - max(gap["start"], a)) for a, b in spoken)
        return gap["seconds"] - overlap
    held = [gap for gap in held if _spoken_seconds(gap) > longest + 0.35]
    count = len(timeline.get("changes") or []) + 1
    result = f"{count} pictures, average {total / count:.1f} s"
    if held:
        result += "; held too long at " + ", ".join(
            f"{format_time(gap['start'])} ({gap['seconds']:.1f} s)" for gap in held[:6])
        result += f" and {len(held) - 6} more" if len(held) > 6 else ""
    add("Visual change", f"every {rules['hold_seconds'][0]:.0f}-{longest:.0f} s", result, not held)

    if timeline.get("loops") is not None:
        loops = timeline["loops"]
        open_loops = [loop for loop in loops if not loop.get("pays_off_at")]
        add("Open loops", "every question pays off", f"{len(loops) - len(open_loops)} of {len(loops)} resolved"
            + ("; open: " + "; ".join(str(loop.get("question"))[:80] for loop in open_loops[:3]) if open_loops else ""),
            bool(loops) and not open_loops)
    reveals = int(timeline.get("reveals") or 0)
    name = "Breathing moments" if kind == DOCUMENTARY else "Beat at the reveal"
    pause_low, pause_high = rules["pause_seconds"]
    add(name, f"{pause_low:g}-{pause_high:g} s after each major reveal", f"{len(spoken)} for {reveals} reveal(s)",
        reveals > 0 and len(spoken) >= reveals)

    words, requested = int(timeline.get("words") or 0), _number(timeline.get("requested_seconds"))
    if words and total:
        rate = words / max(total - sum(b - a for a, b in spoken), 0.1)
        slow, fast = rules["words_per_second"]
        pace = f"{rate:.1f} words/s" if kind == SHORT else f"{rate * 60:.0f} words/min"
        target = f"{slow:g}-{fast:g} words/s" if kind == SHORT else "about 150 words/min"
        length = f"{words} words, {format_time(total)}"
        fits = requested is None or abs(total - requested) <= max(2.0, requested * 0.12)
        add("Words and runtime", target + (f", {format_time(requested)} requested" if requested else ""),
            f"{length}, {pace}", fits and slow * 0.85 <= rate <= fast * 1.1)
    cliches = timeline.get("cliches")
    if cliches is not None:
        add("Fresh language", "no stock phrases or recap ending", ", ".join(cliches) or "none found", not cliches)
    flags = timeline.get("flags") or []
    add("Open flags", "cleared before publishing", f"{len(flags)} open" if flags else "none", not flags,
        open_item=bool(flags))
    return rows
