"""Bind captured narration word timings to frame-aligned motion scenes."""
import hashlib
import json
from pathlib import Path

from src.code_video_word_cues import word_cues
from src.code_video_timing import plan_cues


def read_bundle(directory, audio, duration):
    root = Path(directory)
    def read(name, limit):
        path = root / name
        if path.stat().st_size > limit:
            raise ValueError("Timing bundle exceeds size limit")
        return json.loads(path.read_text(encoding="utf-8"))
    report = read("timing_report.json", 16384)
    words = read("word_timestamps.json", 16000000)
    if not isinstance(report, dict) or report.get("schema") != 1 or report.get("source") not in {"edge_tts_word_boundary", "local_whisper_verified_words"} or report.get("status") != "PASS":
        raise ValueError("Unrecognized timing report")
    if not isinstance(words, list) or report.get("word_count") != len(words):
        raise ValueError("Timing report word count mismatch")
    if report.get("duration_seconds") != duration:
        raise ValueError("Timing report duration mismatch")
    digest = hashlib.sha256()
    with Path(audio).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if report.get("audio_sha256") != digest.hexdigest():
        raise ValueError("Timing report audio fingerprint mismatch")
    if report["source"] == "local_whisper_verified_words":
        from src.narration_word_alignment import validate_words
        fingerprint = hashlib.sha256(json.dumps(words,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest()
        if report.get("words_sha256") != fingerprint:
            raise ValueError("Timing word fingerprint mismatch")
        validate_words(" ".join(row["text"] for row in words), words, duration)
    return words


def localize_words(scenes, duration, words, counts):
    cues = word_cues(scenes, duration, words, counts)
    planned = plan_cues(scenes, duration, cues)
    groups, cursor = [], 0
    for cue, count, scene in zip(cues, counts, planned):
        origin = round(cue["start"] * 24)
        frames = round(scene["seconds"] * 24)
        local = []
        for word in words[cursor:cursor + count]:
            start = max(0, round(word["start"] * 24) - origin)
            end = min(frames, round(word["end"] * 24) - origin)
            if not 0 <= start < end <= frames:
                raise ValueError("Word cannot occupy a full scene-local frame")
            local.append({"start": start / 24, "end": end / 24, "text": word["text"]})
        groups.append(local)
        cursor += count
    return cues, groups
