"""Bounded, real-audio Hindi voice/decoder qualification, not matrix acceptance.

A candidate is chosen on a small fixed set of contrasts independent of the
programme text, before calibration or production. Preserve both actual audio
and raw recognitions; never condition ASR on expected words or accept an
opposite inflection. Every subsequent programme sentence still needs exact QA.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path

VOICES = ("hi-IN-MadhurNeural", "hi-IN-SwaraNeural")
BEAMS = (5, 1)
# Same context on both sides, so the recognizer must distinguish the actual
# ending rather than predict it from an explicitly singular/plural subject.
CONTRASTS = (
    ("ताकि समय पर काम पूरा कर सके।", "ताकि समय पर काम पूरा कर सकें।"),
    ("शायद आज वापस आ जाए।", "शायद आज वापस आ जाएँ।"),
)
CONTROLS = tuple(text for pair in CONTRASTS for text in pair)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def valid_selection(value):
    return (isinstance(value, dict) and value.get("voice") in VOICES
            and type(value.get("beam_size")) is int and value["beam_size"] in BEAMS
            and value.get("policy") == "hindi-contrast-sentence-v1")


def qualify(model, evidence, *, synth=None, inspect=None):
    from src.narration_phrase_qa import inspect_phrases, score
    from core.voice import _synth_edge, _to_wav, _prosody
    if synth is None:
        def synth(text, voice, path):
            rate, pitch = _prosody(0, 1, text)
            mp3 = path.with_suffix(".mp3")
            try:
                asyncio.run(_synth_edge(text, voice, rate, pitch, mp3))
                _to_wav(mp3, path)
            finally:
                mp3.unlink(missing_ok=True)
    inspect = inspect or inspect_phrases
    evidence = Path(evidence)
    evidence.mkdir(parents=True, exist_ok=False)
    report = {"status": "FAIL", "scope": "contrast_qualification_not_matrix_acceptance",
              "controls": list(CONTROLS), "candidates": [], "selection": None}
    report_path = evidence / "qualification.json"
    original_beam = os.environ.get("STUDIO_HINDI_ASR_BEAM_SIZE")
    try:
        for voice in VOICES:
            folder = evidence / voice
            folder.mkdir()
            paths = [folder/f"{index}.wav" for index in range(len(CONTROLS))]
            try:
                for text, path in zip(CONTROLS, paths):
                    synth(text, voice, path)
                hashes = [digest(path) for path in paths]
                if len(set(hashes)) != len(paths):
                    raise ValueError("Duplicate contrast audio")
            except Exception as exc:
                report["candidates"].append({"voice": voice, "error": str(exc)[:300]})
                continue
            for beam in BEAMS:
                candidate = {"voice": voice, "beam_size": beam, "status": "FAIL"}
                report["candidates"].append(candidate)
                os.environ["STUDIO_HINDI_ASR_BEAM_SIZE"] = str(beam)
                try:
                    qa = inspect([{"audio": str(path), "expected": text}
                                  for path, text in zip(paths, CONTROLS)], model, "hindi")
                    candidate["qa"] = qa
                    rows = qa.get("phrases", [])
                    if (qa.get("engine") != "local_faster_whisper" or qa.get("beam_size") != beam
                            or len(rows) != len(paths)):
                        raise ValueError("Incomplete qualification evidence")
                    negative = []
                    for index, row in enumerate(rows):
                        if (row.get("audio_sha256") != hashes[index]
                                or digest(paths[index]) != hashes[index]
                                or row.get("expected_sha256") != hashlib.sha256(CONTROLS[index].encode()).hexdigest()):
                            raise ValueError("Contrast fingerprint mismatch")
                        # Same actual recognition, deliberately wrong expected
                        # contrast. It must reject the opposite meaning.
                        negative.append(score(CONTROLS[index ^ 1], row["observed_transcript"], language="hindi"))
                    candidate["negative_controls"] = negative
                    if (qa["status"] == "PASS"
                            and all(row.get("status") == "PASS" and row.get("word_error_rate") == 0
                                    and row.get("edits") == [] for row in rows)
                            and all(row["status"] == "REVIEW" and row["edits"] for row in negative)):
                        candidate["status"] = "PASS"
                        report["selection"] = {"voice": voice, "beam_size": beam,
                                               "policy": "hindi-contrast-sentence-v1"}
                        report["status"] = "PASS"
                        return report["selection"]
                except Exception as exc:
                    candidate["error"] = str(exc)[:300]
        raise ValueError("No Hindi voice/decoder passed both sides of the fixed contrast qualification")
    finally:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                               encoding="utf-8")
        if original_beam is None:
            os.environ.pop("STUDIO_HINDI_ASR_BEAM_SIZE", None)
        else:
            os.environ["STUDIO_HINDI_ASR_BEAM_SIZE"] = original_beam
