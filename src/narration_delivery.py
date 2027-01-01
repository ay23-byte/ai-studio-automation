"""Named delivery intents for narration, and the envelope each one resolves to.

Mission 03 item 9. Two things were true of delivery before this module:

1. ``core.voice._contextual_delivery`` already varied rate, pitch, intensity and
   pause per phrase, but it named its outcomes after *punctuation cues*
   (``explanation``, ``question``, ``suspense``, ``emphasis``, ``conclusion``,
   ``narration``). The delivery a reviewer is asked to approve is named after
   intent (curiosity, suspense, serious explanation, educational clarity,
   documentary storytelling, neutral news reporting), and nothing in the build
   reported which intent a phrase was actually delivered as.

2. Every production workflow sets ``TTS_DELIVERY_PROFILE`` (``general_shorts``,
   ``daily_news``, ``longform_documentary``), and that value was written into two
   report fields and hashed into the voice signature -- but no synthesis code
   read it. Three distinct names, one identical delivery. The documentary build
   differed only through ``CHATTERBOX_PLAYBACK_SPEED=0.90`` and
   ``TTS_PROSODY_PROFILE=documentary``.

This module closes both gaps without touching sound. It resolves an intent per
phrase and states, per profile, the envelope that is in force -- which makes
delivery observable and QA-verifiable. It deliberately does **not** alter the
certified ``-6%/+0Hz``-class numbers: those are the envelope PN-003/PN-012 were
qualified against, and changing how a channel *sounds* needs a listening
review, not a merge. ``profile_is_consulted`` reports honestly whether a declared
profile has any acoustic effect today, so a reader is never told a channel has a
distinct delivery when it does not.
"""
from __future__ import annotations

import re

# The six delivery intents the mission names, plus the three structural cues the
# existing engine recognises. ``envelope`` values are what
# core/voice.py produces today for TTS_PROSODY_PROFILE=contextual; they are
# recorded here so the mapping can be tested rather than remembered.
INTENTS: dict[str, dict[str, object]] = {
    "curiosity": {
        "available": False,
        "envelope": None,
        "basis": "Asked for by the mission. Nothing in the current engine can "
                 "raise curiosity without a pitch lift that the certified "
                 "envelope does not carry, so it is reported as unavailable "
                 "rather than approximated by the question cue.",
    },
    "suspense": {
        "available": True,
        "envelope": {"rate": "-6%", "pitch": "-1Hz", "pause_scale": 1.0, "intensity": 0.55},
        "basis": "Ellipsis-terminal phrase (core/voice.py:_contextual_delivery).",
        "cue": "suspense",
    },
    "serious_explanation": {
        "available": True,
        "envelope": {"rate": "-5%", "pitch": "+0Hz", "pause_scale": 1.0, "intensity": 0.35},
        "basis": "Numeric or 20+ word phrase: dense material is delivered slower "
                 "and flatter, which is the same reading a documentary uses for "
                 "a serious explanation.",
        "cue": "explanation",
    },
    "educational_clarity": {
        "available": False,
        "envelope": None,
        "basis": "Not implemented. Educational clarity needs phrase-level "
                 "emphasis on the taught term, and the engine's own contract "
                 "states these are 'phrase delivery controls, not word-level "
                 "emphasis or emotion' (core/voice.py:_prosody). Reporting the "
                 "question cue as clarity would be a false claim.",
    },
    "documentary_storytelling": {
        "available": True,
        "envelope": {"rate": "-6%", "pitch": "+0Hz", "pause_scale": 1.06, "intensity": 0.35},
        "basis": "TTS_PROSODY_PROFILE=documentary, including the added settling "
                 "pause after a dense phrase (core/voice.py:_pause_after) and "
                 "CHATTERBOX_PLAYBACK_SPEED in the long-form workflow.",
    },
    "neutral_news_reporting": {
        "available": True,
        "envelope": {"rate": "+3%", "pitch": "+0Hz", "pause_scale": 1.0, "intensity": 0.0},
        "basis": "The daily-news workflow sets no TTS_PROSODY_PROFILE, so "
                 "_prosody returns the configured flat baseline. News is "
                 "therefore neutral by omission rather than by declaration -- "
                 "named here so the omission is a decision on the record.",
    },
    # Structural cues the engine recognises but the mission did not name.
    "question": {
        "available": True,
        "envelope": {"rate": "-2%", "pitch": "+2Hz", "pause_scale": 1.0, "intensity": 0.55},
        "basis": "Interrogative terminal punctuation (core/voice.py:_contextual_delivery).",
        "cue": "question",
    },
    "emphasis": {
        "available": True,
        "envelope": {"rate": "+0%", "pitch": "+2Hz", "pause_scale": 1.0, "intensity": 0.60},
        "basis": "Exclamatory terminal punctuation (core/voice.py:_contextual_delivery).",
        "cue": "emphasis",
    },
    "conclusion": {
        "available": True,
        "envelope": {"rate": "-4%", "pitch": "-1Hz", "pause_scale": 1.0, "intensity": 0.40},
        "basis": "Closing discourse marker (core/voice.py:_contextual_delivery).",
        "cue": "conclusion",
    },
    "narration": {
        "available": True,
        "envelope": {"rate": "-1%", "pitch": "+0Hz", "pause_scale": 1.0, "intensity": 0.45},
        "basis": "Default connective tissue between marked phrases.",
        "cue": "narration",
    },
}

# Profile names the production workflows declare, and the intent each one is
# aiming at. ``acoustic`` records whether that declaration changes any parameter
# today -- the honest answer for two of the three is no.
PIPELINE_PROFILES: dict[str, dict[str, object]] = {
    "general_shorts": {"intent": "curiosity", "acoustic": False,
                       "note": "Declared in make_shorts.yml; the engine reads "
                               "TTS_PROSODY_PROFILE, not this value."},
    "daily_news": {"intent": "neutral_news_reporting", "acoustic": False,
                   "note": "Declared in daily-news-auto-short.yml. News is flat "
                           "because no prosody profile is set, not because the "
                           "profile was consulted."},
    "longform_documentary": {"intent": "documentary_storytelling", "acoustic": True,
                             "note": "Backed in practice by TTS_PROSODY_PROFILE="
                                     "documentary and CHATTERBOX_PLAYBACK_SPEED."},
    "balanced": {"intent": "narration", "acoustic": False,
                 "note": "The default when a build declares nothing."},
}

_CUE_TO_INTENT = {
    "suspense": "suspense",
    "explanation": "serious_explanation",
    "question": "question",
    "emphasis": "emphasis",
    "conclusion": "conclusion",
    "narration": "narration",
}


def _phrase_ending(text: str) -> str:
    return str(text or "").rstrip().rstrip("\"'”’»)]}").rstrip()


def cue_for(phrase: str) -> str:
    """The structural cue the production engine recognises for this phrase.

    Kept in sync with core/voice.py:_contextual_delivery by tests rather than by
    import, because that function returns a five-tuple of parameters and this
    module must stay free of provider/env dependencies.
    """
    text = _phrase_ending(phrase)
    if re.search(r"\d", text) or len(text.split()) >= 20:
        return "explanation"
    if text.endswith(("?", "؟")):
        return "question"
    if text.endswith(("...", "…")):
        return "suspense"
    if text.endswith("!"):
        return "emphasis"
    if re.match(r"(?i)^(in conclusion|in summary|therefore|निष्कर्ष|इसलिए|अंत में)(?=\s|[,।:]|$)", text):
        return "conclusion"
    return "narration"


def intent_for(phrase: str) -> str:
    """Named delivery intent a phrase resolves to, from its structural cue."""
    return _CUE_TO_INTENT.get(cue_for(phrase), "narration")


def envelope(intent: str) -> dict[str, object] | None:
    entry = INTENTS.get(intent) or {}
    return entry.get("envelope") if entry.get("available") else None


def available_intents() -> tuple[str, ...]:
    return tuple(name for name, entry in INTENTS.items() if entry.get("available"))


def unavailable_intents() -> tuple[str, ...]:
    return tuple(name for name, entry in INTENTS.items() if not entry.get("available"))


def profile_for(name: str | None) -> dict[str, object]:
    key = str(name or "balanced").strip().lower()
    return PIPELINE_PROFILES.get(key, {"intent": None, "acoustic": False,
                                       "note": f"unrecognised profile {key!r}"})


def profile_is_consulted(name: str | None) -> bool:
    """Whether a declared TTS_DELIVERY_PROFILE changes anything today."""
    return bool(profile_for(name).get("acoustic"))


def resolve(phrase: str, *, profile: str | None = None, position: int | None = None,
            total: int | None = None) -> dict[str, object]:
    """Full delivery record for one phrase: cue, intent, envelope, and honesty flags."""
    cue = cue_for(phrase)
    intent = _CUE_TO_INTENT.get(cue, "narration")
    declared = profile_for(profile)
    return {
        "phrase_sha256": _digest(phrase),
        "cue": cue,
        "intent": intent,
        "envelope": envelope(intent),
        "declared_profile": str(profile or "balanced"),
        "declared_profile_intent": declared.get("intent"),
        "declared_profile_acoustic": bool(declared.get("acoustic")),
        "position": position,
        "of": total,
    }


def _digest(text: str) -> str:
    import hashlib
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:16]


def report(phrase: str, *, profile: str | None = None, position: int | None = None,
           total: int | None = None) -> dict[str, object]:
    """Structure safe to embed in a narration report."""
    row = resolve(phrase, profile=profile, position=position, total=total)
    row["unavailable_intents"] = list(unavailable_intents())
    row["notice"] = ("Recorded delivery intent. No parameter in this report was "
                     "inferred from the audio, and no value here certifies that "
                     "the performance sounds professional.")
    return row
