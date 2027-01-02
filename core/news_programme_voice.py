"""Produce one verified news master and derive scene audio for captions and avatars."""
import hashlib
import math
import subprocess
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin, render_timeout
from core.narration_integrity import narration_identity
from core.news_short_evidence import NEWS_SCENE_GAP
from core.review_contract import sha256_file, write_json


def scene_ranges(texts, timings, seconds):
    """Recover exact scene boundaries from the reviewed words, never estimated WPM."""
    cursor = 0
    previous = 0.0
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Invalid bulletin duration")
    ranges = []
    for text in texts:
        expected = text.split()
        offset = 0
        first = cursor
        while offset < len(expected):
            if cursor >= len(timings):
                raise ValueError("Missing news narration timings")
            start, end, chunk = timings[cursor]
            words = chunk.split()
            if (not words or words != expected[offset:offset+len(words)]
                    or not math.isfinite(start) or not math.isfinite(end)
                    or start < previous - 0.001 or end <= start):
                raise ValueError("News phrase differs from approved words or timing")
            if cursor == first and abs(start - previous - (NEWS_SCENE_GAP if cursor else 0)) > 0.001:
                raise ValueError("Unexpected news scene gap")
            previous = end
            cursor += 1
            offset += len(words)
        if first == cursor:
            raise ValueError("Empty news scene")
        ranges.append((timings[first][0], previous, first, cursor))
    if not ranges or cursor != len(timings) or abs(seconds - previous) > 0.04:
        raise ValueError("News timing does not cover the complete master")
    start, _, first, cursor = ranges[-1]
    ranges[-1] = (start, seconds, first, cursor)
    return ranges


def render_programme(scenes, build_dir, language, gender, synth, reference):
    from core.production_speech import synthesise_checked, record_session, verify_report
    from core.voice import _screen_narration_audio
    root = Path(build_dir) / "bulletin"
    texts = [scene["say"] for scene in scenes]
    text = " ".join(texts)
    master, timings = synthesise_checked(synth, text, root, language=language, gender=gender,
                                          news_scenes=texts)
    if Path(master).resolve() != (root / "voice.wav").resolve():
        raise ValueError("Unexpected news master location")
    report_path = root / "narration_synthesis_report.json"
    _, report = narration_identity(master, report_path, text, language=language, phrase_count=len(timings))
    record_session(report_path, report, language, reference)
    verify_report(report, language, reference)
    identity, report = narration_identity(master, report_path, text, language=language, phrase_count=len(timings))
    ranges = scene_ranges(texts, timings, report["assembled_duration_seconds"])
    for i, (start, end, first, stop) in enumerate(ranges):
        directory = Path(build_dir) / f"voice_{i:02d}"
        directory.mkdir(parents=True, exist_ok=True)
        output = directory / "voice.wav"
        subprocess.run([ffmpeg_bin(), "-v", "error", "-y", "-i", str(master),
                        "-af", f"atrim=start={start:.9f}:end={end:.9f},asetpts=PTS-STARTPTS",
                        "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", str(output)],
                       check=True, timeout=render_timeout())
        screen = _screen_narration_audio(output, label=f"News scene {i+1}", characters=len(texts[i]))
        duration = screen["decoded_seconds"]
        if abs(duration - (end-start)) > 0.002:
            raise ValueError("Extracted news scene timing changed")
        # Strict QA belongs to the programme. Never relabel a slice as an
        # independently mastered or speaker-verified recording.
        scene_report = {k: report[k] for k in ("actual_engine", "requested_engine", "fallback_reason",
                        "language", "voice", "delivery_profile", "speaker_reference_sha256")}
        scene_report.update(
            audio_sha256=sha256_file(output), text_sha256=hashlib.sha256(texts[i].encode()).hexdigest(),
            programme_source={**identity, "start": start, "end": end, "phrase_range": [first, stop]},
            assembled_duration_seconds=duration, chunk_count=stop-first,
            speech_seconds=sum(b-a for a,b,_ in timings[first:stop]),
            signal_screen=dict(version=1, phrase_count=stop-first,
                               minimum_phrase_non_silent_seconds=report["signal_screen"]["minimum_phrase_non_silent_seconds"],
                               assembled_non_silent_seconds=screen["non_silent_seconds"]))
        write_json(directory / "narration_synthesis_report.json", scene_report)
    if sha256_file(master) != identity["audio_sha256"] or sha256_file(report_path) != identity["report_sha256"]:
        raise ValueError("News master changed during scene extraction")
    return master
