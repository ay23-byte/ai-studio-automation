"""Documentary-only narration acceptance and chapter-aware sound planning.

Technical checks catch incomplete or disallowed narration providers; they do not
claim to measure whether a voice sounds natural. Full listening review remains
mandatory before release.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import shutil
from pathlib import Path
from typing import Any

from core.ffmpeg_utils import ffmpeg_bin, render_timeout


ALLOWED_DOCUMENTARY_ENGINES = {"chatterbox", "nvidia_magpie"}


def _normalise_words(value: str) -> str:
    return " ".join(re.findall(r"[\w]+", str(value or "").casefold(), flags=re.UNICODE))


def validate_narration_contract(report: dict[str, Any], timings: list,
                                expected_text: str = "", language: str = "") -> dict[str, Any]:
    """Validate provider provenance, complete phrase timing and basic pacing."""
    issues: list[str] = []
    warnings: list[str] = []
    if not isinstance(report, dict):
        report = {}
    engine = str(report.get("actual_engine") or "").strip().lower()
    requested = str(report.get("requested_engine") or "").strip().lower()
    if engine == "kokoro":
        from core.kokoro_local import verified_review
        if not verified_review(report) or (language and report.get("language") != language):
            issues.append("Kokoro render identity or language is unverified.")
        warnings.append("Private Kokoro review only. Publication remains blocked.")
    elif engine not in ALLOWED_DOCUMENTARY_ENGINES:
        issues.append(f"Disallowed documentary narration engine: {engine or 'missing'}")
    if requested and requested != engine:
        issues.append(f"Requested narration engine {requested} resolved to {engine}; silent provider fallback is forbidden.")
    if report.get("fallback_reason"):
        issues.append("Narration synthesis recorded a provider fallback; rebuild with the selected neural voice.")
    if report.get("voice_changed"):
        issues.append("Narration changed voice during synthesis.")
    chunks = int(report.get("chunk_count") or 0)
    if chunks <= 0 or len(timings) != chunks:
        issues.append(f"Narration phrase/timing count mismatch: report={chunks}, timings={len(timings)}.")
    # A silence the script asked for, after a reveal, is not a synthesis defect.
    authored = {row.get("after_phrase"): float(row.get("seconds") or 0)
                for row in report.get("authored_pauses") or [] if isinstance(row, dict)}
    previous_end = 0.0
    spoken: list[str] = []
    for index, item in enumerate(timings, start=1):
        try:
            start, end, phrase = float(item[0]), float(item[1]), str(item[2])
        except (TypeError, ValueError, IndexError):
            issues.append(f"Narration timing row {index} is malformed.")
            continue
        if start < 0 or end <= start:
            issues.append(f"Narration timing row {index} has a non-positive interval.")
        if index > 1 and start < previous_end - 0.08:
            issues.append(f"Narration timing overlaps at phrase {index}.")
        if index > 1 and start - previous_end > max(1.5, authored.get(index - 1, 0.0) + 0.1):
            warnings.append(f"Unusually long inter-phrase gap before phrase {index}: {start - previous_end:.2f}s.")
        previous_end = max(previous_end, end)
        normalized = _normalise_words(phrase)
        if not normalized:
            issues.append(f"Narration timing row {index} contains no spoken words.")
        if spoken and normalized == spoken[-1]:
            issues.append(f"Duplicate adjacent narration phrase at row {index}.")
        spoken.append(normalized)
    duration = float(report.get("assembled_duration_seconds") or 0)
    speech_seconds = float(report.get("speech_seconds") or 0)
    words = int(report.get("words") or 0)
    wpm = (words / speech_seconds * 60.0) if speech_seconds > 0 else 0.0
    if duration <= 0 or speech_seconds <= 0:
        issues.append("Narration duration metrics are missing or zero.")
    if words <= 0:
        issues.append("Narration word count is missing or zero.")
    if wpm and not 90 <= wpm <= 190:
        warnings.append(f"Measured narration pace is {wpm:.1f} words/min; inspect for rushed or overly slow delivery.")
    if expected_text and words and abs(words - len(expected_text.split())) > max(3, int(len(expected_text.split()) * 0.08)):
        warnings.append("Synthesis word count differs from the authored narration; inspect pronunciation substitutions and phrase coverage.")
    phrase_languages = report.get("chatterbox_phrase_languages") or []
    if engine == "chatterbox" and len(phrase_languages) != chunks:
        issues.append("Chatterbox per-phrase language routing metadata is incomplete.")
    if engine == "chatterbox" and any(code not in {"hi", "en"} for code in phrase_languages):
        issues.append("Chatterbox phrase language metadata contains an unsupported language code.")
    if language == "hinglish" and engine == "chatterbox":
        scripts = set(phrase_languages)
        if not {"hi", "en"}.issubset(scripts):
            warnings.append("Hinglish narration did not route phrases through both Hindi and English Chatterbox language IDs.")
    return {
        "schema_version": 1,
        "status": "FAIL" if issues else ("REVIEW" if warnings else "PASS"),
        "provider": engine or None,
        "requested_provider": requested or None,
        "voice": report.get("voice"),
        "language": language or report.get("language"),
        "phrase_count": chunks,
        "timing_count": len(timings),
        "assembled_duration_seconds": round(duration, 3) if duration else None,
        "speech_words_per_minute": round(wpm, 1) if wpm else None,
        "issues": issues,
        "warnings": warnings,
        "naturalness_assessment": "not_automated",
        "human_listening_review_required": True,
        "human_listening_review_status": "pending",
    }


def write_narration_contract(build_dir: str | Path, timings: list,
                             expected_text: str = "", language: str = "") -> dict[str, Any]:
    root = Path(build_dir)
    report_path = root / "narration_synthesis_report.json"
    if not report_path.is_file():
        raise FileNotFoundError("Narration synthesis report is missing; refusing documentary audio production.")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    contract = validate_narration_contract(report, timings, expected_text, language)
    destination = root / "documentary_audio_contract.json"
    destination.write_text(json.dumps(contract, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if contract["status"] == "FAIL":
        raise RuntimeError("Documentary narration contract failed: " + "; ".join(contract["issues"]))
    return contract


def chapter_music_cue_plan(sections: list[dict], total_seconds: float) -> list[dict[str, Any]]:
    """Create one deterministic instrumental cue per chapter, not per visual shot."""
    from core.audio_production import music_profile
    groups: list[dict[str, Any]] = []
    for index, section in enumerate(sections):
        duration = max(0.0, float(section.get("_dur") or 0.0))
        if duration <= 0:
            continue
        chapter_key = section.get("_chapter_index", index)
        if groups and groups[-1]["chapter_key"] == chapter_key:
            groups[-1]["duration"] += duration
            groups[-1]["topic_parts"].append(" ".join(
                str(section.get(key) or "") for key in ("title", "narration", "topic")
            ))
        else:
            groups.append({
                "chapter_key": chapter_key,
                "source_index": index,
                "title": str(section.get("title") or f"Chapter {len(groups) + 1}"),
                "duration": duration,
                "topic_parts": [" ".join(
                    str(section.get(key) or "") for key in ("title", "narration", "topic")
                )],
            })
    rows = []
    cursor = 0.0
    for index, group in enumerate(groups):
        topic = " ".join(group["topic_parts"])
        profile = music_profile(topic, "documentary")
        duration = group["duration"]
        rows.append({
            "chapter": index + 1,
            "source_index": group["source_index"],
            "title": group["title"],
            "topic_text": topic,
            "start_seconds": round(cursor, 3),
            "end_seconds": round(cursor + duration, 3),
            "duration_seconds": round(duration, 3),
            "mood": profile["mood"],
            "description": profile["description"],
            "tempo_bpm": profile["tempo_bpm"],
            "music_source": "original_synthesised_instrumental",
            "boundary_fade_seconds": 0.35 if index else 0.0,
        })
        cursor += duration
    if not rows:
        raise ValueError("No positive chapter durations are available for the documentary music plan.")
    difference = float(total_seconds) - cursor
    if abs(difference) > max(2.0, float(total_seconds) * 0.03):
        raise ValueError(f"Chapter music plan spans {cursor:.2f}s but narration spans {float(total_seconds):.2f}s.")
    if abs(difference) > 0.001:
        rows[-1]["duration_seconds"] = round(rows[-1]["duration_seconds"] + difference, 3)
        rows[-1]["end_seconds"] = round(float(total_seconds), 3)
        rows[-1]["credits_tail_seconds"] = round(max(0.0, difference), 3)
    return rows


def create_chapter_music_bed(sections: list[dict], path: str | Path,
                             total_seconds: float) -> tuple[Path, list[dict[str, Any]]]:
    """Render a chapter-aware original instrumental bed with short boundary fades."""
    from core.audio_production import create_original_music_bed
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    plan = chapter_music_cue_plan(sections, total_seconds)
    work = path.parent / (path.stem + "_cues")
    work.mkdir(parents=True, exist_ok=True)
    inputs: list[str] = []
    filters: list[str] = []
    durations = [float(cue["duration_seconds"]) for cue in plan]
    if len(plan) == 1:
        cue = plan[0]
        section = sections[cue["source_index"]]
        topic = str(cue.get("topic_text") or " ".join(
            str(section.get(key) or "") for key in ("title", "narration", "topic")
        ))
        stem = work / "chapter_01.wav"
        create_original_music_bed(stem, durations[0], topic, "documentary", fade_edges=True)
        shutil.copyfile(stem, path)
    else:
        crossfade = max(0.05, min(0.75, min(durations) / 4.0))
        for index, cue in enumerate(plan):
            section = sections[cue["source_index"]]
            topic = str(cue.get("topic_text") or " ".join(
                str(section.get(key) or "") for key in ("title", "narration", "topic")
            ))
            stem = work / f"chapter_{index + 1:02d}.wav"
            # Pad every stem except the last by ``crossfade`` so chaining acrossfade
            # keeps total duration exact without dipping to silence between chapters.
            synth_dur = durations[index] + (crossfade if index < len(plan) - 1 else 0.0)
            create_original_music_bed(stem, synth_dur, topic, "documentary", fade_edges=False)
            cue["crossfade_seconds"] = round(crossfade, 3) if index < len(plan) - 1 else 0.0
            inputs += ["-i", str(stem)]
        # Build pairwise acrossfade chain: [0:a][1:a] -> [cf1]; [cf1][2:a] -> [cf2]...
        current = "[0:a]"
        for index in range(1, len(plan)):
            nxt = f"[cf{index}]" if index < len(plan) - 1 else "[joined]"
            filters.append(
                f"{current}[{index}:a]acrossfade=d={crossfade:.3f}:c1=tri:c2=tri{nxt}"
            )
            current = nxt
        total_dur = sum(durations)
        in_fade = min(1.0, total_dur / 8.0)
        out_fade = min(1.5, total_dur / 6.0)
        filters.append(
            f"[joined]afade=t=in:st=0:d={in_fade:.3f},"
            f"afade=t=out:st={max(0.0, total_dur - out_fade):.3f}:d={out_fade:.3f}[out]"
        )
        subprocess.run(
            [ffmpeg_bin(), "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filters),
             "-map", "[out]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(path)],
            check=True, timeout=render_timeout(),
        )
    if not path.is_file() or path.stat().st_size < 1000:
        raise RuntimeError("Chapter-aware documentary music bed was not rendered.")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    shutil.rmtree(work, ignore_errors=True)
    for cue in plan:
        cue["bed_sha256"] = digest
    return path, plan
