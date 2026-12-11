"""Conservative estimated SRT timings for a supplied narration transcript.

This is a review-only fallback, not speech forced alignment. Never label
these cues word-synchronized or publish-ready.
"""
import math
import os
import tempfile
from pathlib import Path
from src.production_v2.subtitles import _caption_cues, timestamp


def estimate(text, seconds):
    if not isinstance(text, str) or not text.strip() or len(text) > 100000:
        raise ValueError("Valid narration transcript required")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 1 <= seconds <= 1800:
        raise ValueError("Invalid narration duration")
    cues = _caption_cues(text.strip(), 7, 42)
    if not cues or len(cues) > 1800 or seconds / len(cues) < 0.5:
        raise ValueError("Narration is too dense for readable estimated captions")
    weights = [max(1, len(cue.split())) for cue in cues]
    total = sum(weights)
    elapsed = 0
    previous = 0
    result = []
    for index, (cue, weight) in enumerate(zip(cues, weights), 1):
        elapsed += weight
        end = round(seconds * 1000 * elapsed / total)
        if end - previous < 300:
            raise ValueError("Estimated subtitle timing would be unreadably short")
        result.append(f"{index}\n{timestamp(previous / 1000)} --> {timestamp(end / 1000)}\n{cue}\n")
        previous = end
    return "\n".join(result)


def write_estimate(text, seconds, output):
    from core.review_contract import write_json
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    content = estimate(text, seconds)
    # A failed write must not damage an existing caption file.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                     prefix=".captions-", suffix=".srt", delete=False) as stream:
        staging=Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            staging.unlink(missing_ok=True)
            raise
    os.replace(staging, output)
    evidence = {"method": "proportional_text_estimate", "word_aligned": False,
                "narration_text_matches_recording": "UNVERIFIED",
                "review_status": "REVIEW_REQUIRED", "seconds": seconds}
    write_json(output.with_suffix(".timing.json"), evidence)
    return output
