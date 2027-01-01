"""Independent local Hindi CTC recognition; no reference-text conditioning."""
from functools import lru_cache
from pathlib import Path
import subprocess

from core.ffmpeg_utils import ffmpeg_bin


@lru_cache(maxsize=1)
def _load(model_dir):
    from transformers import Wav2Vec2Processor, Wav2Vec2ForCTC
    # Use the plain CTC processor, not an automatically selected processor
    # with an external language model. The latter expects logits rather
    # than greedy token IDs. Load only local weights, never remote code.
    processor = Wav2Vec2Processor.from_pretrained(model_dir, local_files_only=True,
                                                  trust_remote_code=False)
    model = Wav2Vec2ForCTC.from_pretrained(model_dir, local_files_only=True,
                                         weights_only=True)
    model.eval()
    return processor, model


def transcribe(audio, model_dir):
    import numpy as np
    import torch
    model_dir = Path(model_dir).resolve()
    if not model_dir.is_dir():
        raise ValueError("Local Hindi CTC model directory required")
    processor, model = _load(str(model_dir))
    result = subprocess.run(
        [ffmpeg_bin(), "-nostdin", "-v", "error", "-i", str(audio),
         "-t", "120.1", "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
        capture_output=True, check=True, timeout=60)
    samples = np.frombuffer(result.stdout, dtype="<f4").copy()
    if not 3200 <= len(samples) <= 1920000 or not np.isfinite(samples).all():
        raise ValueError("Invalid secondary ASR audio")
    inputs = processor(samples, sampling_rate=16000, return_tensors="pt")
    with torch.inference_mode():
        ids = model(**inputs).logits.argmax(dim=-1)
    return processor.batch_decode(ids)[0]


def corroborate(primary, secondary):
    """Strict consensus: disagreement cannot override the original gate."""
    if primary["status"] == secondary["status"] == "PASS":
        return "PASS", "both_recognizers_match"
    if primary["status"] != secondary["status"]:
        return "REVIEW", "recognizer_disagreement"
    return "REVIEW", "both_recognizers_require_review"


def bounded_rescue(primary, secondary):
    """Bounded independent confirmation of a near-miss primary result.

    The primary recognizer stays authoritative when it passes. When it
    reports a bounded disagreement (<=2 token edits on a >=5-token phrase),
    an independent recognizer family that transcribed the same audio
    exactly (WER=0, blind to the reference text) confirms the spoken
    content; systematic single-decoder mishearings (run 51320367770:
    राज़ heard रास, ट्यूब्स heard क्यूब्स) are then distinguishable from
    genuine misspeech. Anything beyond the bound stays REVIEW for
    regeneration. Neither transcript is rewritten; both are retained by
    the caller for audit.
    """
    if primary["status"] == "PASS":
        return "PASS", "primary_match_secondary_not_consulted"
    edits = primary.get("edits") or []
    words = primary.get("expected_words") or 0
    if (secondary["status"] == "PASS" and secondary.get("word_error_rate") == 0
            and not secondary.get("edits") and len(edits) <= 2 and words >= 5):
        return "PASS", "bounded_secondary_rescue_v1"
    return "REVIEW", "bounded_secondary_rescue_not_met"
