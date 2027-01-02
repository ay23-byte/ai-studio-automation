"""Native Edge speaking rates and rests for the three editorial formats."""
from __future__ import annotations

import os
from typing import NamedTuple


class Cadence(NamedTuple):
    rate: int
    opening: int
    closing: int
    pause_scale: float
    pitch_lift: int


PROFILES = {
    "general_shorts": Cadence(10, 12, 7, 0.72, 3),
    "daily_news": Cadence(8, 9, 6, 0.78, 1),
    "longform_documentary": Cadence(4, 5, 2, 0.95, 2),
}


def active():
    if os.getenv("TTS_FIXED_DELIVERY", "").strip() == "1":
        return None
    return PROFILES.get(os.getenv("STUDIO_EDGE_CADENCE", ""))


def phrase(cadence, index, total, cue):
    """Use restrained lifts for questions and allow more time for figures."""
    rate = cadence.rate
    if index == 0:
        rate = cadence.opening
    elif index == total - 1:
        rate = cadence.closing
    rate += {"explanation": -4, "suspense": -5, "conclusion": -2,
             "question": -1, "emphasis": 1}.get(cue, 0)
    pitch = {"question": cadence.pitch_lift, "emphasis": cadence.pitch_lift,
             "conclusion": -1, "suspense": -1}.get(cue, 0)
    return f"{max(0, rate):+d}%", f"{pitch:+d}Hz"
