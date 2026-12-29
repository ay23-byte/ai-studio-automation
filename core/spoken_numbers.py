"""Deterministic English spoken forms for numbers, years, decimals and percentages (Batch B).

This module is a library. It is not wired into the narration path. Changing the text that the TTS
engines receive changes the ASR comparison target, so production wiring needs live narration
verification first (PN-015/PN-016 were verified against the current text). Until then nothing in the
production pipeline calls this module.

Scope, deliberately narrow:

* Cardinal integers, including thousands separators (``1,000`` -> ``one thousand``).
* Decimals (``3.5`` -> ``three point five``).
* Percentages (``12%`` -> ``twelve percent``).
* Four-digit years 1100-2099 spoken as pairs (``2026`` -> ``twenty twenty-six``, ``1905`` -> ``nineteen oh five``).

Not handled, and left as written: dates, ordinals, currency, units, alphanumeric tokens (``5G``,
``CO2``, ``v2.1``), and anything that is not a clean standalone number. Those are gaps, not guesses.
"""
from __future__ import annotations

import re

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
         "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_SCALES = [(10 ** 12, "trillion"), (10 ** 9, "billion"), (10 ** 6, "million"), (10 ** 3, "thousand")]
MAX_VALUE = 10 ** 15 - 1

_NUMBER = re.compile(r"(?<![\w.,\-])(-?\d{1,3}(?:,\d{3})+|-?\d+)(?:\.(\d+))?(%?)(?!\w|\.\d|,\d|-\d)")


def _under_hundred(n: int) -> str:
    if n < 20:
        return _ONES[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] if ones == 0 else f"{_TENS[tens]}-{_ONES[ones]}"


def _under_thousand(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append(f"{_ONES[hundreds]} hundred")
    if rest:
        if hundreds:
            parts.append("and")
        parts.append(_under_hundred(rest))
    return " ".join(parts)


def cardinal(n: int) -> str:
    """English words for an integer in ``[-MAX_VALUE, MAX_VALUE]``."""
    if not isinstance(n, int) or isinstance(n, bool):
        raise TypeError("cardinal() takes an int")
    if abs(n) > MAX_VALUE:
        raise ValueError(f"value outside the supported range (+/-{MAX_VALUE})")
    if n < 0:
        return f"minus {cardinal(-n)}"
    if n == 0:
        return "zero"
    parts = []
    for size, name in _SCALES:
        chunk, n = divmod(n, size)
        if chunk:
            parts.append(f"{_under_thousand(chunk)} {name}")
    if n:
        parts.append(_under_thousand(n))
    return " ".join(parts)


def year(value: int) -> str:
    """Spoken four-digit year for 1100-2099; other values use the cardinal form."""
    if not 1100 <= value <= 2099:
        return cardinal(value)
    if 2000 <= value <= 2009:
        return "two thousand" if value == 2000 else f"two thousand {_ONES[value - 2000]}"
    high, low = divmod(value, 100)
    if low == 0:
        return f"{cardinal(high)} hundred"
    if low < 10:
        return f"{cardinal(high)} oh {_ONES[low]}"
    return f"{_under_hundred(high)} {_under_hundred(low)}"


def _looks_like_year(token: str) -> bool:
    return len(token) == 4 and token.isdigit() and 1100 <= int(token) <= 2099


def _spoken_match(match: re.Match) -> str:
    whole, fraction, percent = match.group(1), match.group(2), match.group(3)
    digits = whole.replace(",", "")
    if fraction is None and not percent and "," not in whole and _looks_like_year(digits):
        return year(int(digits))
    if abs(int(digits)) > MAX_VALUE:
        return match.group(0)
    words = cardinal(int(digits))
    if fraction is not None:
        words = f"{words} point {' '.join(_ONES[int(d)] for d in fraction)}"
    if percent:
        words = f"{words} percent"
    return words


# A number hyphenated onto a name is still spoken in full, but ``_NUMBER``
# deliberately skips it (its lookbehind excludes a hyphen), so the voice was fed
# the literal token "Caesium-133". Batch B2 run 52488719864 [2] narrated that
# line correctly and the recognizer still wrote "cesium, 1333" — the raw
# hyphen-plus-digits shape is what both the voice and the decoder mangle.
# Expanding it changes nothing about what is said, and the QA expectation
# ("Caesium-133" -> caesium + num133) is untouched because the authored script
# is never rewritten.
#   Caesium-133 -> Caesium one hundred and thirty-three
#   COVID-19    -> COVID nineteen
#   AM-1990     -> AM nineteen ninety
# Left alone on purpose: digit-digit ranges ("1945-1947"), letter-suffixed
# identifiers ("H-1B"), dimension pairs ("3-4"), and decimals ("v2.1").
_ATTACHED_NUMBER = re.compile(r"(?<=[A-Za-z])-(\d{1,7})(?![A-Za-z0-9])")


def _spoken_attached(match: re.Match) -> str:
    digits = match.group(1)
    if _looks_like_year(digits):
        return " " + year(int(digits))
    if int(digits) > MAX_VALUE:
        return match.group(0)
    return " " + cardinal(int(digits))


def normalise_numbers(text: str) -> str:
    """Replace standalone numbers, years, decimals and percentages with English words.

    Anything ambiguous is left alone: numbers attached to letters or digits (``5G``, ``CO2``, ``v2.1``),
    ranges (``2024-2025``), and digit grouping that is not thousands grouping (``1,00,000``).
    A number hyphenated onto a name is expanded (``Caesium-133``), because it is
    spoken in full and the raw shape is what the voice and decoder mangle.
    Text without numbers is returned unchanged.
    """
    if not isinstance(text, str):
        raise TypeError("normalise_numbers() takes a str")
    return _ATTACHED_NUMBER.sub(_spoken_attached, _NUMBER.sub(_spoken_match, text))


# ---------------------------------------------------------------------------
# Hyphenated number compounds in authored narration
# ---------------------------------------------------------------------------
# Run 52354412207 (General Shorts, English) authored the line
#   "Caesium-one-thirty-three atoms vibrate at a staggering rate."
# and the narration gate received, for that phrase,
#   observed "Cesium atoms vibrate at a staggering rate."
# The number was not merely misheard: bounded re-synthesis of the SAME
# hyphenated string reproduced the same result, so the phrase could never be
# repaired and the build was discarded after the sample budget.
#
# Hyphenating a spoken multi-word number is a presentation choice, not a spoken
# one: "one-thirty-three" and "one thirty three" are the same four syllables.
# Expanding the hyphens before synthesis changes nothing about what is said but
# removes a token shape the voice and the recognizer both mangle. This is
# applied to the SCRIPT (so the QA expectation and the TTS input stay identical)
# and never to a transcript.
_ENGLISH_NUMBER_WORDS = frozenset(
    _ONES + [word for word in _TENS if word] +
    ["hundred", "thousand", "million", "billion", "trillion", "and", "point", "oh"]
)
_HYPHEN_RUN = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]+(?:-[A-Za-z]+)+)(?![A-Za-z0-9])")


def _is_number_segment(segment: str) -> bool:
    return segment.lower() in _ENGLISH_NUMBER_WORDS


def expand_number_compounds(text: str) -> str:
    """Replace hyphens inside a run that joins English number words with spaces.

    Only runs where at least one adjacent pair of segments is *both* number
    words are expanded, so ordinary hyphenation ("state-of-the-art",
    "three-dimensional", "STS-31") is left exactly as written. Idempotent.
    """
    if not isinstance(text, str) or "-" not in text:
        return text if isinstance(text, str) else ""

    def replacement(match: re.Match) -> str:
        segments = match.group(1).split("-")
        adjacent_numbers = any(
            _is_number_segment(left) and _is_number_segment(right)
            for left, right in zip(segments, segments[1:])
        )
        return " ".join(segments) if adjacent_numbers else match.group(1)

    return _HYPHEN_RUN.sub(replacement, text)
