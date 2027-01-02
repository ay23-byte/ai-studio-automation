"""Main pipeline: takes a script dict, builds a video, returns output path."""
import math, random, re, subprocess, os, tempfile, time
from pathlib import Path
from core import config as cfg
from core.voice import (CHATTERBOX_PRONUNCIATION_VERSION, NarrationIncompleteError,
                        _speech_chunks, chatterbox_reference_fingerprint, pick_voice, synthesise)
from core.images import generate_image, fetch_clip, generate_ai_video
from core.db import save_video, update_video
from core.cinematic_shot_planner import plan_cinematic_shots, write_cinematic_shot_plan

from core import edit_rhythm, ffmpeg_utils
from core.jobs import Checkpoint, stable_hash
from core.source_evidence import research_source_records
from core.repair_history import record_repair

W_S, H_S = 1080, 1920   # Shorts
W_L, H_L = 1920, 1080   # Long-form
FADE = 0.3
TAIL = 0.6

def validate_documentary_visual_coverage(shot_timeline, narration_seconds,
                                           min_non_presenter_ratio=0.65,
                                           max_presenter_ratio=0.25):
    """Fail closed if presenter footage displaces the documentary's actual visuals."""
    total = max(float(narration_seconds), 0.0)
    if total <= 0:
        raise ValueError("Narration duration must be positive for visual coverage QA.")
    presenter_seconds = 0.0
    non_presenter_seconds = 0.0
    for shot in shot_timeline:
        media = shot.get("_media") or {}
        if not media.get("path"):
            continue
        duration = max(0.0, float(shot.get("_dur") or 0.0))
        if shot.get("presenter_mode"):
            presenter_seconds += duration
        else:
            non_presenter_seconds += duration
    presenter_ratio = presenter_seconds / total
    non_presenter_ratio = non_presenter_seconds / total
    if presenter_ratio > max_presenter_ratio:
        raise RuntimeError(
            f"Presenter footage occupies {presenter_ratio:.1%} of the documentary; "
            f"maximum allowed is {max_presenter_ratio:.0%}. Presenter must be an intro, not the documentary."
        )
    if non_presenter_ratio < min_non_presenter_ratio:
        raise RuntimeError(
            f"Only {non_presenter_ratio:.1%} of the documentary has non-presenter visuals; "
            f"at least {min_non_presenter_ratio:.0%} is required."
        )
    return {
        "narration_seconds": round(total, 3),
        "presenter_seconds": round(presenter_seconds, 3),
        "non_presenter_seconds": round(non_presenter_seconds, 3),
        "presenter_ratio": round(presenter_ratio, 4),
        "non_presenter_ratio": round(non_presenter_ratio, 4),
        "minimum_non_presenter_ratio": min_non_presenter_ratio,
        "maximum_presenter_ratio": max_presenter_ratio,
    }


def _media_seconds(path) -> float:
    """Duration of a rendered asset; a zero-length asset is a failed stage."""
    seconds = ffmpeg_utils.probe_duration(path)
    if not math.isfinite(seconds) or seconds <= 0:
        raise RuntimeError(f"Could not read a valid duration from {Path(path).name}.")
    return seconds


def _checkpoint_visual_files(path, build_dir=None):
    """Track media and its provenance; never follow a sidecar out of the build."""
    path = Path(path)
    resolved = path.resolve()
    root = Path(build_dir).resolve() if build_dir is not None else None
    if root is not None:
        resolved.relative_to(root)
    files = [str(resolved)]
    sidecar = Path(str(path) + ".source.json")
    if sidecar.is_symlink():
        raise ValueError("A visual provenance sidecar must not be a symbolic link.")
    if sidecar.is_file():
        sidecar_resolved = sidecar.resolve()
        if root is not None:
            sidecar_resolved.relative_to(root)
        files.append(str(sidecar_resolved))
    return files


def _documentary_graphic(checkpoint, shot, duration, folder, scene, style):
    """Re-use a native shot only if the exact clip and its sidecar are intact."""
    import hashlib

    from core import graphic_scenes
    from core.jobs import resume_enabled

    def render(directory):
        return graphic_scenes.render_graphic_scene(shot, duration, directory, scene, style=style)

    kind = str(shot.get("visual_type") or "").lower()
    if (kind not in graphic_scenes._SUPPORTED_KINDS or kind == "map"
            or os.getenv("STUDIO_MOTION_ENGINE", "native") != "native"):
        return render(folder)
    sources = ("graphic_scenes.py", "fonts.py", "visual_style_bible.py")
    if shot.get("diagram_type") == "lunar_phase":
        sources += ("lunar_motion.py",)
    code = [hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in sources]
    fields = ("visual_type", "title", "subject", "visual_prompt", "diagram_type", "lunar_view", "phase_range",
              "source_refs", "source_label", "chart_spec", "timeline_events", "on_screen_text",
              "kpi_spec", "comparison_spec", "lower_third_spec")
    signature = stable_hash("native-graphic-v1", {key: shot.get(key) for key in fields}, duration,
                            style, code, ffmpeg_utils.ffmpeg_bin())
    stage = f"native_{scene}"
    record = checkpoint.get(stage)
    root = (Path(folder)/"visual_attempts").resolve()
    if resume_enabled() and isinstance(record, dict) and isinstance(record.get("result"), str):
        path = Path(record["result"])
        if (path.name == scene+".mp4" and not path.is_symlink() and path.is_file()
                and path.resolve().is_relative_to(root)
                and not path.with_suffix(".mp4.source.json").is_symlink()):
            files = _checkpoint_visual_files(path, folder)
            if len(files) == 2 and checkpoint.is_done(stage, signature, files=files):
                return path
    clip = render(_new_visual_attempt_dir(folder, scene+"-"))
    if clip:
        files = _checkpoint_visual_files(clip, folder)
        if len(files) == 2:
            checkpoint.mark(stage, "done", input_hash=signature, result=str(Path(clip).resolve()), files=files)
    return clip


def _new_visual_attempt_dir(build_dir, prefix):
    """Preserve prior output/sidecars instead of reusing stale provenance on retry."""
    root = Path(build_dir) / "visual_attempts"
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=root))


def _verify_documentary_visuals(timeline, report):
    """Ensure each final render input still matches the recorded dossier."""
    from core.visual_integrity import verify_visual
    shots = report.get("shots") if isinstance(report, dict) else None
    if not isinstance(shots, list) or len(shots) != len(timeline) or not shots:
        raise ValueError("The documentary visual dossier does not match the render timeline.")
    for index, (entry, shot) in enumerate(zip(timeline, shots), 1):
        media = (entry.get("_media") or {}).get("path") if isinstance(entry, dict) else None
        if not isinstance(shot, dict) or not media:
            raise ValueError(f"Documentary shot {index} has no verified render input.")
        if Path(str(media)).resolve() != Path(str(shot.get("media_path") or "")).resolve():
            raise ValueError(f"Documentary shot {index} changed its recorded media path.")
        verify_visual(media, shot, label=f"Documentary shot {index}")


def _digest_render_inputs(paths):
    from core.narration_integrity import regular_file
    from core.review_contract import sha256_file

    return {key: sha256_file(regular_file(path, key.replace("_sha256", ""))) for key, path in paths.items()}


def _render_verified_documentary(timeline, visual_report, build_dir, voice, captions, total,
                                 output, music, render, voice_binding):
    """Publish only if narration, visual and rights inputs stay consistent."""
    import json
    from core.narration_integrity import regular_file
    from core.review_contract import write_json
    from core.visual_integrity import documentary_render_identity

    build, output, captions = Path(build_dir), Path(output), Path(captions)
    dossier = build / "visual_review_report.json"
    licences, credits = build / "licenses.csv", build / "credits.txt"
    report, script, voice_timings = (build / name for name in
                                     ("narration_synthesis_report.json", "script.json", "voice_timings.json"))
    identity_path = build / "documentary_render_identity.json"
    # A crash cannot leave a success identity for a different render attempt.
    write_json(identity_path, {"schema_version": 2, "kind": "documentary", "status": "rendering"})
    _verify_voice_inputs(build, voice, voice_binding)
    if json.loads(dossier.read_text(encoding="utf-8")) != visual_report:
        raise ValueError("Documentary visual dossier changed before rendering.")
    inputs = {"visual_report_sha256": dossier, "captions_sha256": captions,
              "licences_sha256": licences, "credits_sha256": credits}
    before = _digest_render_inputs(inputs)
    _verify_documentary_visuals(timeline, visual_report)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=f".{output.stem}.candidate-", suffix=output.suffix or ".mp4",
                                     dir=output.parent, delete=False) as handle:
        candidate = Path(handle.name)
    try:
        render(timeline, voice, captions, total, candidate, music,
               credits_path=credits, work_dir=build / "render_work")
        regular_file(candidate, "Documentary candidate video")
        _verify_documentary_visuals(timeline, visual_report)
        _verify_voice_inputs(build, voice, voice_binding)
        if _digest_render_inputs(inputs) != before:
            raise ValueError("Documentary visual/rights dossier or captions changed during rendering.")
        identity = documentary_render_identity(candidate, captions, dossier, licences, credits,
                                               voice, report, script, voice_timings)
        os.replace(candidate, output)
        write_json(identity_path, identity)
    finally:
        candidate.unlink(missing_ok=True)
    return identity_path


def _verify_short_visuals(build, media):
    from core.asset_manifest import verified_shorts_media

    recorded = verified_shorts_media(build, len(media))
    for index, (item, path) in enumerate(zip(media, recorded), 1):
        if not isinstance(item, dict) or not item.get("path") or Path(item["path"]).resolve() != path:
            raise ValueError(f"Short scene {index} does not match its recorded render visual.")


def _render_verified_short(media, lens, cuts, build_dir, voice, captions, total, output, music,
                           render, voice_binding, prepared_inputs):
    """Keep the prior MP4 unless every recorded Short input survives the render."""
    from core.narration_integrity import regular_file
    from core.review_contract import write_json
    from core.visual_integrity import shorts_render_identity

    build, output, captions = Path(build_dir), Path(output), Path(captions)
    manifest, licences, credits = (build / name for name in ("asset_manifest.json", "licenses.csv", "credits.txt"))
    report, script, voice_timings, scene_timing = (build / name for name in
        ("narration_synthesis_report.json", "script.json", "voice_timings.json", "scene_timing.json"))
    identity_path = build / "shorts_render_identity.json"
    write_json(identity_path, {"schema_version": 1, "kind": "standard_short", "status": "rendering"})
    _verify_voice_inputs(build, voice, voice_binding)
    _verify_short_visuals(build, media)
    inputs = {"asset_manifest_sha256": manifest, "licences_sha256": licences,
              "credits_sha256": credits, "scene_timing_sha256": scene_timing}
    if _digest_render_inputs(inputs) != prepared_inputs:
        raise ValueError("Short visual, rights or scene timing evidence changed before rendering.")
    inputs["captions_sha256"] = captions
    before = _digest_render_inputs(inputs)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=f".{output.stem}.candidate-", suffix=output.suffix or ".mp4",
                                     dir=output.parent, delete=False) as handle:
        candidate = Path(handle.name)
    try:
        render(media, lens, cuts, voice, captions, total, candidate, music, work_dir=build / "render_work")
        regular_file(candidate, "Short candidate video")
        _verify_short_visuals(build, media)
        _verify_voice_inputs(build, voice, voice_binding)
        if _digest_render_inputs(inputs) != before:
            raise ValueError("Short visual, rights, scene timing or captions evidence changed during rendering.")
        identity = shorts_render_identity(candidate, captions, manifest, licences, credits, voice,
                                          report, script, voice_timings, scene_timing)
        os.replace(candidate, output)
        write_json(identity_path, identity)
    finally:
        candidate.unlink(missing_ok=True)
    return identity_path


def _caption_fonts(header: str, *samples) -> str:
    """Use a Devanagari-capable family when any visible caption is Hindi.

    Root cause: every style named ``Noto Sans`` (Latin only), so Hindi captions
    depended on whatever fallback font the machine happened to have.
    """
    from core.fonts import ass_font_name
    family = ass_font_name(" ".join(str(sample or "") for sample in samples))
    return header if family == "Noto Sans" else header.replace(",Noto Sans,", f",{family},")


def robotic_narration_problem(build_dir):
    """Refuse a declared robotic narrator before an expensive documentary render.

    This also catches an explicitly requested offline voice, not only a fallback.
    ``LONGFORM_ALLOW_ROBOTIC_NARRATION=1`` permits a diagnostic render, but does
    not change the review-package release gate.
    """
    if os.getenv("LONGFORM_ALLOW_ROBOTIC_NARRATION", "").strip().lower() in ("1", "true", "yes"):
        return None
    from core.review_packaging import PRODUCTION_NARRATOR_ENGINES, ROBOTIC_ENGINES, narration_metadata
    narration = narration_metadata(build_dir)
    engine = str(narration.get("provider") or "").strip().lower()
    if engine == "kokoro":
        import json
        from core.kokoro_local import verified_review
        report = json.loads((Path(build_dir) / "narration_synthesis_report.json").read_text(encoding="utf8"))
        if verified_review(report):
            return None
        return "Kokoro private review needs pinned model, voice bank, package and signal evidence."
    if engine in PRODUCTION_NARRATOR_ENGINES:
        return None
    if engine not in ROBOTIC_ENGINES:
        return (f"Narration failed: the declared voice engine ({engine or 'missing'}) is not a recognised "
                "production adapter; rebuild with a supported narrator.")
    if narration.get("fallback_used"):
        return (f"Narration failed, no natural voice was available: {narration.get('fallback_reason') or 'no reason recorded'} "
                f"Only the robotic offline voice ({engine}) was left. Audio QA never accepts it, so the build "
                "stops here instead of rendering a film that would be refused. Start a new run; if the same "
                "phrase stops every voice again, the wording of that phrase is the cause.")
    return (f"Narration failed: the declared voice ({engine}) is a robotic or test narrator, "
            "not a production documentary voice. Choose a suitable narrator and start a new run.")


def _assert_validated_voice_report(voice_path, report_path, text, language, breaks=None):
    """Require the synthesis screen to describe this audio and voice request."""
    import json

    from core.narration_integrity import narration_identity
    # Reproduce synthesis-time chunking from the report's recorded engine,
    # not ambient env (see core.visual_integrity._validate_render_narration).
    matrix_split = None
    try:
        recorded = json.loads(Path(report_path).read_text(encoding="utf-8"))
        engine = recorded.get("actual_engine") if isinstance(recorded, dict) else None
        if isinstance(engine, str) and engine.strip():
            matrix_split = engine.strip().lower() == "edge"
    except (OSError, ValueError):
        pass
    try:
        _, report = narration_identity(
            voice_path, report_path, text, label="Narration", language=language,
            phrase_count=len(_speech_chunks(text, language=language, breaks=breaks,
                                            matrix_split=matrix_split)))
    except (OSError, ValueError, TypeError) as exc:
        raise NarrationIncompleteError(
            "Narration screening evidence is missing, invalid or does not match the audio and requested text.") from exc
    return report


def _validated_voice_timings(timings, text, language, report, breaks=None):
    """Check ordered timing/text coverage for the exact narration being built."""
    recorded_engine = (report or {}).get("actual_engine") if isinstance(report, dict) else None
    matrix_split = (str(recorded_engine).strip().lower() == "edge"
                    if isinstance(recorded_engine, str) and recorded_engine.strip() else None)
    expected = _speech_chunks(text, language=language, breaks=breaks,
                              matrix_split=matrix_split)
    if not expected or not isinstance(timings, (list, tuple)) or len(timings) != len(expected):
        raise NarrationIncompleteError("Narration timings do not cover every requested phrase.")
    try:
        duration = float(report.get("assembled_duration_seconds"))
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("invalid assembled duration")
        validated, previous_end = [], 0.0
        for index, (row, phrase) in enumerate(zip(timings, expected)):
            if not isinstance(row, (list, tuple)) or len(row) != 3:
                raise ValueError("invalid timing row")
            start, end = float(row[0]), float(row[1])
            if (not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start
                    or start < previous_end - 0.001 or str(row[2]) != phrase
                    or (index == 0 and start > 0.05)):
                raise ValueError("invalid phrase timing or text")
            validated.append((start, end, phrase))
            previous_end = end
        tolerance = max(0.35, duration * 0.01, len(expected) * 0.04)
        if abs(duration - previous_end) > tolerance:
            raise ValueError("timings do not span the assembled narration")
        return validated
    except (TypeError, ValueError, OverflowError) as exc:
        raise NarrationIncompleteError("Narration timings are invalid or do not match the requested text and audio.") from exc


def _voice_stage(checkpoint, text, bd, language, gender, refuse_robotic=False, breaks=None):
    """Reuse narration only when its inputs, output bytes and screening evidence match.

    ``breaks`` are the silences written into the script (``edit_rhythm.voice_breaks``).
    """
    import json
    from core.production_speech import production_session, record_session, synthesise_checked, verify_report
    timings_path = Path(bd) / "voice_timings.json"
    voice_path = Path(bd) / "voice.wav"
    report_path = Path(bd) / "narration_synthesis_report.json"
    engine = os.getenv("TTS_ENGINE", "chatterbox").strip().lower()
    reference = chatterbox_reference_fingerprint() if engine == "chatterbox" else None
    if engine == "kokoro":
        from core.kokoro_local import review_identity
        reference = review_identity(language, gender)
    policy_names = ("STUDIO_PRODUCTION_NARRATION", "STUDIO_STRICT_NARRATION_QA", "TTS_PROSODY_PROFILE",
                    "STUDIO_SPEAKER_REFERENCE_SHA256", "TTS_REQUIRE_ENGINE", "TTS_REJECT_ROBOTIC_FALLBACK", "LONGFORM_ALLOW_ROBOTIC_NARRATION",
                    "NVIDIA_TTS_ENABLED", "NVIDIA_TTS_MODEL", "NVIDIA_TTS_VOICE", "TTS_RATE", "TTS_PITCH",
                    "TTS_OPENING_RATE", "TTS_CLOSING_RATE", "NARRATION_MAX_CHARS_PER_SECOND", "CI", "GITHUB_ACTIONS",
                    "TTS_FIXED_DELIVERY", "STUDIO_EDGE_CADENCE",
                    "TTS_ACRONYM_LETTER_SPELLING", "TTS_ENGLISH_SPOKEN_FORMS")
    from core.voice import shipped_pronunciation_map
    signature = stable_hash("voice-signal-screen-v3", text, language, gender, engine,
                            shipped_pronunciation_map(language),
                            # Prevent whole-track reuse across cadence revisions.
                            "edge-format-cadence-v2"
                            if engine == "edge" and language in {"hindi", "hinglish"} else None,
                            reference,
                            CHATTERBOX_PRONUNCIATION_VERSION if engine == "chatterbox" else None,
                            os.getenv("CHATTERBOX_CFG_WEIGHT", "0.3"),
                            os.getenv("TTS_VOICE", ""), pick_voice(language, gender),
                            os.getenv("TTS_PRONUNCIATION_MAP", ""),
                            os.getenv("CHATTERBOX_CACHE_MODEL_TAG", "multilingual-v3"),
                            os.getenv("CHATTERBOX_PLAYBACK_SPEED", "1.04"),
                            os.getenv("TTS_PAUSE_SCALE", "1.0"),
                            os.getenv("TTS_DELIVERY_PROFILE", "balanced"),
                            os.getenv("VOICE_COMPRESSOR_RATIO", "2.2"),
                            os.getenv("VOICE_COMPRESSOR_MAKEUP_DB", "1.0"),
                            refuse_robotic, {name: os.getenv(name, "") for name in policy_names},
                            *([sorted(breaks.items())] if breaks else []))
    pacing = {"breaks": breaks} if breaks else {}

    def run():
        with production_session(language, gender, synthesise):
            path, timings = synthesise_checked(synthesise, text, bd, language=language, gender=gender, **pacing)
            if Path(path).resolve() != voice_path.resolve():
                raise NarrationIncompleteError("Narration provider returned an unexpected audio path.")
            report = _assert_validated_voice_report(voice_path, report_path, text, language, breaks)
            # Edge anchors are synthesized inside the session; bind the record
            # to that session fingerprint. Chatterbox keeps its pipeline reference.
            session_reference = (os.environ.get("STUDIO_SPEAKER_REFERENCE_SHA256", reference)
                                 if engine == "edge" else reference)
            record_session(report_path, report, language, session_reference)
        timings = _validated_voice_timings(timings, text, language, report, breaks)
        if refuse_robotic:
            # Raised inside the checkpointed step, so a later run speaks the narration again.
            problem = robotic_narration_problem(bd)
            if problem:
                raise RuntimeError(problem)
        timings_path.write_text(json.dumps(timings, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        return str(path)

    path = checkpoint.run("voice", run, input_hash=signature,
                          files=[voice_path.name, timings_path.name, report_path.name])
    if Path(path or voice_path).resolve() != voice_path.resolve():
        raise NarrationIncompleteError("The resumed narration points to an unexpected audio path.")
    report = _assert_validated_voice_report(voice_path, report_path, text, language, breaks)
    verify_report(report, language, reference)
    if refuse_robotic:
        problem = robotic_narration_problem(bd)
        if problem:
            raise RuntimeError(problem)
    try:
        timings = json.loads(timings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NarrationIncompleteError("Narration timings are missing or unreadable.") from exc
    return voice_path, _validated_voice_timings(timings, text, language, report, breaks)


def _snapshot_voice_inputs(build_dir, voice, text, language, timings, kind, *, script=None):
    """Check and hash the voice stage while retaining its exact requested script."""
    import json
    from core.narration_integrity import regular_file
    from core.review_contract import read_json, sha256_file
    from core.visual_integrity import script_narration

    build, voice = Path(build_dir), Path(voice)
    expected_voice = build / "voice.wav"
    if voice.is_symlink() or voice.resolve() != expected_voice.resolve():
        raise NarrationIncompleteError("Narration is not the build's regular voice.wav.")
    paths = {"voice_sha256": voice, "narration_report_sha256": build / "narration_synthesis_report.json",
             "voice_timings_sha256": build / "voice_timings.json", "script_sha256": build / "script.json"}
    try:
        for key, path in paths.items():
            regular_file(path, key.replace("_sha256", ""))
        saved_script = read_json(paths["script_sha256"], what="render script")
        if (script is not None and saved_script != script) or script_narration(saved_script, kind) != text:
            raise ValueError("Narration does not match the build script.")
        breaks = edit_rhythm.voice_breaks(saved_script, kind)
        report = _assert_validated_voice_report(voice, paths["narration_report_sha256"], text, language, breaks)
        saved_timings = json.loads(paths["voice_timings_sha256"].read_text(encoding="utf-8"))
        if (_validated_voice_timings(saved_timings, text, language, report, breaks) !=
                _validated_voice_timings(timings, text, language, report, breaks)):
            raise ValueError("Narration timings changed after the voice stage.")
        return {key: sha256_file(path) for key, path in paths.items()}
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise NarrationIncompleteError("Narration, timings or script are missing or inconsistent.") from exc


def _bind_voice_inputs(build_dir, voice, text, language, timings, kind, script):
    """Remember the completed voice stage before potentially lengthy visual work."""
    hashes = _snapshot_voice_inputs(build_dir, voice, text, language, timings, kind, script=script)
    return {"kind": kind, "text": text, "language": language, "timings": tuple(timings), "hashes": hashes}


def _verify_voice_inputs(build_dir, voice, binding):
    current = _snapshot_voice_inputs(build_dir, voice, binding["text"], binding["language"],
                                     binding["timings"], binding["kind"])
    if current != binding["hashes"]:
        raise NarrationIncompleteError("Narration, timings or script changed after the voice stage; rebuild it.")
    return current


def measured_runtime_report(script, narration, narration_seconds):
    """Compare measured narration with both the lower and upper runtime bounds.

    The report is checked before any footage is fetched. The lower bound prevents
    under-length films; the upper bound prevents expensive renders that cannot meet
    the requested duration. Set LONGFORM_MAX_MEASURED_RUNTIME_FRACTION to tune the
    upper tolerance (default 1.10).
    """
    words = len(str(narration or "").split())
    seconds = float(narration_seconds or 0)
    target = (script.get("runtime_validation") or {}).get("target_minutes")
    try:
        floor = float(os.getenv("LONGFORM_MIN_MEASURED_RUNTIME_FRACTION", "0.80") or 0.80)
    except ValueError:
        floor = 0.80
    try:
        ceiling = float(os.getenv("LONGFORM_MAX_MEASURED_RUNTIME_FRACTION", "1.10") or 1.10)
    except ValueError:
        ceiling = 1.10
    floor = min(1.0, max(0.0, floor))
    ceiling = max(0.0, ceiling)
    if ceiling < floor:
        raise ValueError("LONGFORM_MAX_MEASURED_RUNTIME_FRACTION must be >= the minimum runtime fraction.")
    report = {
        "target_minutes": target, "narration_seconds": round(seconds, 3),
        "narration_minutes": round(seconds / 60.0, 2), "words": words,
        "words_per_minute": round(words / seconds * 60.0, 1) if seconds > 0 else 0.0,
        "minimum_fraction": floor, "maximum_fraction": ceiling,
        "fraction_of_target": None, "status": "NOT_APPLICABLE", "issue": None,
    }
    if target:
        fraction = seconds / (float(target) * 60.0)
        report["fraction_of_target"] = round(fraction, 4)
        if fraction < floor:
            report["status"] = "FAIL"
            report["issue"] = (
                f"The narration runs {seconds / 60.0:.1f} minutes, {fraction:.0%} of the requested "
                f"{float(target):g} minutes (at least {floor:.0%} is required). The script has {words} words, "
                f"spoken at {report['words_per_minute']:.0f} words a minute. "
                "Refusing to render an under-length documentary.")
        elif fraction > ceiling:
            report["status"] = "FAIL"
            report["issue"] = (
                f"The narration runs {seconds / 60.0:.1f} minutes, {fraction:.0%} of the requested "
                f"{float(target):g} minutes (maximum {ceiling:.0%} is allowed). The script has {words} words, "
                f"spoken at {report['words_per_minute']:.0f} words a minute. "
                "Refusing to fetch footage or render an over-length documentary; shorten the narration and retry.")
        else:
            report["status"] = "PASS"
    return report


def max_shot_seconds():
    """Longest time one B-roll picture may stay on screen: ``LONGFORM_MAX_SHOT_SECONDS`` (12, 0 = no limit)."""
    try:
        value = float(os.getenv("LONGFORM_MAX_SHOT_SECONDS", "12") or 12)
    except ValueError:
        value = 12.0
    return 0.0 if value <= 0 else max(4.0, value)


def split_long_beat(shot, acquire, limit_seconds, max_parts=4):
    """Cover one long narration beat with several different pictures instead of one.

    A storyboard beat can last 30-40 seconds in a long documentary; one clip looping for that
    long reads as a slideshow. The beat keeps its narration, prompt and search terms, and
    ``acquire(part_number)`` is asked for another asset ({"type", "path"}) for each further
    part. When no further asset exists the last picture found simply stays for the rest of
    the beat, so the timeline never has a gap. Returns the shots in order; their durations
    add up to the beat's original duration.
    """
    duration = float(shot.get("_dur") or 0.0)
    if not limit_seconds or duration <= limit_seconds:
        return [shot]
    import math
    parts = min(int(max_parts), int(math.ceil(duration / float(limit_seconds))))
    if parts <= 1:
        return [shot]
    part_seconds = duration / parts
    start = float(shot.get("_start") or 0.0)
    shots = [shot]
    for number in range(2, parts + 1):
        try:
            media = acquire(number)
        except Exception as exc:
            print(f"  additional picture {number} for this beat failed: {type(exc).__name__}: {exc}")
            media = None
        if not media:
            break
        extra = dict(shot)
        # A single narration passage spans the entire beat. Its later
        # pictures cannot consume the same chapter text a second time.
        extra.pop("narration_passage", None)
        extra["_media"] = media
        extra["beat_part"] = number
        if extra.get("title"):
            extra["title"] = ""            # the chapter heading belongs to the first picture only
        shots.append(extra)
    shot["_beat_seconds"] = duration
    shot["beat_part"] = 1
    for index, item in enumerate(shots):
        item["_start"] = start + index * part_seconds
        item["_dur"] = part_seconds
        item["beat_parts"] = len(shots)
    shots[-1]["_dur"] = duration - part_seconds * (len(shots) - 1)
    return shots


def _resume_documentary_beat(checkpoint, stage, signature, shot, result):
    """Restore every saved part of a beat only when all media and sidecars match."""
    record = checkpoint.get(stage)
    if (not isinstance(result, dict) or result.get("fallback_card")
            or not isinstance(record, dict) or record.get("result") != result):
        return None
    parts = result.get("parts")
    if not isinstance(parts, list) or not 1 <= len(parts) <= 4:
        return None  # Legacy single-path records cannot prove a split beat was preserved.
    try:
        total = float(shot["_dur"])
        base_start = float(shot["_start"])
        if not math.isfinite(total) or not math.isfinite(base_start) or total <= 0:
            return None
        files, restored, cursor = [], [], 0.0
        for index, part in enumerate(parts):
            media = part["media"]
            path = Path(media["path"])
            path.resolve().relative_to(checkpoint.build_dir.resolve())
            offset, duration = float(part["offset"]), float(part["duration"])
            if (not isinstance(media, dict) or not media.get("type") or not math.isfinite(offset)
                    or not math.isfinite(duration) or duration <= 0 or abs(offset - cursor) > 0.01):
                return None
            if index == 0 and path.stat().st_size <= 1000:
                return None
            files.extend(_checkpoint_visual_files(path, checkpoint.build_dir))
            item = dict(shot)
            item.update({"_media": dict(media), "_start": base_start + offset, "_dur": duration})
            if part.get("beat_part") is not None:
                item["_beat_seconds"] = total
                item["beat_part"] = part["beat_part"]
                item["beat_parts"] = part["beat_parts"]
                if index:
                    item.pop("narration_passage", None)
                    item["title"] = ""
            restored.append(item)
            cursor += duration
        if abs(cursor - total) > 0.01 or not checkpoint.is_done(stage, signature, files=files):
            return None
        return restored
    except (KeyError, TypeError, ValueError, OSError):
        return None


def replacement_search_brief(plan, problem):
    """Lighting-aware re-fetch brief for an unusable picture.

    An exposure defect must pivot the replacement search instead of repeating
    the same dark (or blown-out) result: append an explicit lighting ask to the
    beat's own brief. Non-exposure defects keep the original brief unchanged.
    """
    brief = str((plan or {}).get("brief") or "")
    lowered = str(problem or "").lower()
    if "underexposed" in lowered or "overexposed" in lowered:
        brief = (brief + " | properly exposed, well lit, balanced lighting, "
                 "not dark or washed out").strip(" |")
    return brief


def repair_unusable_pictures(shot_timeline, replace, check=None, max_attempts=3):
    """Replace, before the edit, every B-roll picture that the picture audit would refuse.

    The audit of the finished film cannot be overridden, and it runs after everything else, so
    one black clip used to cost the whole build. Here each shot that carries ``_picture_repair``
    (B-roll found or generated for a storyboard beat) is measured with the audit's own rule on
    the seconds it shows. ``replace(shot, problem, attempt)`` returns another asset
    ({"type", "path"}, optionally ``"project_graphic": True`` for a card drawn by this project,
    which is not measured again) or None when nothing else exists.

    Returns one record per shot that had a problem; ``"resolved"`` says whether it was replaced.
    """
    if check is None:
        from core.visual_consistency import media_picture_problem

        def check(path, seconds):
            return media_picture_problem(path, window_seconds=seconds, dark_margin=0.0, check_size=True)

    records = []
    for index, shot in enumerate(shot_timeline):
        media = shot.get("_media") or {}
        if not shot.get("_picture_repair") or not media.get("path") or media.get("project_graphic"):
            continue
        problem = check(media["path"], shot.get("_dur"))
        if not problem:
            continue
        record = {"shot": index + 1, "problem": problem, "original": str(media["path"]),
                  "attempts": 0, "resolved": False, "replacement": None}
        while problem and record["attempts"] < max_attempts:
            record["attempts"] += 1
            try:
                new_media = replace(shot, problem, record["attempts"])
            except Exception as exc:
                print(f"  replacement {record['attempts']} for shot {index + 1} failed: {type(exc).__name__}: {exc}")
                new_media = None
            if (not isinstance(new_media, dict) or not new_media.get("path")
                    or new_media.get("type") not in {"image", "video"}):
                continue
            shot["_media"] = new_media
            record["replacement"] = str(new_media.get("path"))
            problem = None if new_media.get("project_graphic") else check(new_media["path"], shot.get("_dur"))
        record["resolved"] = not problem
        if problem:
            record["remaining_problem"] = problem
        records.append(record)
    return records


def _clamp_beat_text(text):
    from core.documentary_editorial_qa import clamp_display_text
    return clamp_display_text(text)


def rights_card_path(build_dir, shot, plan, attempt):
    """Unique disclosed-card path for one rights replacement.

    Plan-less shots (chapter slates, presenters, graphic scenes) would all
    render ``rightscard_0_0_<attempt>.jpg`` — later swaps overwrite earlier
    ones, the register then sees the same asset twice within 90 seconds and
    marks BOTH rows blocked forever, and the repair fails closed (run32).
    The token derives from the shot's own media path and start time, so every
    shot gets its own file while repeats stay deterministic.
    """
    import hashlib as _hashlib
    plan = plan or {}
    chapter, beat = int(plan.get("chapter") or 0), int(plan.get("beat") or 0)
    token = _hashlib.sha1(
        f"{(shot.get('_media') or {}).get('path')}|{shot.get('_start')}".encode("utf-8")
    ).hexdigest()[:8]
    return Path(build_dir) / f"rightscard_{chapter}_{beat}_{attempt}_{token}.jpg"


def clamp_shot_display_text(shot_timeline) -> list:
    """Clamp every overlay field the editorial visual QA reads.

    ``documentary_editorial_qa`` checks ``on_screen_text or title``; only
    the former was clamped at its construction sites, so a long ``title``
    (run31: shot_0019, 49 characters) sailed into the review package.
    Clamp both fields on every shot just before the dossier is built.
    """
    from core.documentary_editorial_qa import clamp_display_text
    for shot in shot_timeline:
        if not isinstance(shot, dict):
            continue
        for key in ("on_screen_text", "title"):
            value = shot.get(key)
            if isinstance(value, str) and value.strip():
                shot[key] = clamp_display_text(value)
    return shot_timeline


def licence_row_repairable(row) -> bool:
    """Whether a licence-register row blocks the package's rights QA.

    Delegates to ``core.asset_licensing.package_blocks_use`` — the SAME rule
    ``scripts.package_longform_review`` applies to ``qa/assets.json`` — so
    the pre-render repair and the package can never disagree (run31: a
    mirrored copy of the rule let blocked rows reach packaging).
    """
    from core.asset_licensing import package_blocks_use
    return package_blocks_use(row)


def _read_licence_rows(csv_path) -> list[dict]:
    import csv as _csv
    path = Path(csv_path)
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(_csv.DictReader(handle))


def repair_blocked_rights(shot_timeline, build_dir, replace, max_rounds=2, build=None):
    """Replace every shot the licence register blocks, before the render.

    The review package fails closed on any non-eligible row, so a blocked clip
    must never reach the render. Round structure mirrors
    ``repair_unusable_pictures``: round 1 tries a replacement fetch, the next
    round's rebuilt register verifies it and falls back to the disclosed
    project card; the final rebuild reports what still blocks. Returns
    ``(records, final_report_or_None, remaining_shot_ids)`` — ``final_report``
    is None when nothing needed a rebuild (the caller's report stands).
    """
    root = Path(build_dir)

    def _build():
        from core.asset_licensing import build_licence_register
        return build_licence_register(shot_timeline, root)

    if build is None:
        build = _build
    records, resolved = [], set()

    def _targets():
        # Visibility must match the package: it counts EVERY register row, so
        # a blocked row behind a project-graphic card (or any other media
        # flag) must be repaired here too — skipping such shots let run31's
        # blocked rows reach qa/assets.json.
        out = []
        for index, shot in enumerate(shot_timeline, start=1):
            shot_id = f"shot_{index:04d}"
            if shot_id in resolved:
                continue
            media = shot.get("_media") or {}
            if not media.get("path"):
                continue
            for row in _read_licence_rows(root / "licenses.csv"):
                if str(row.get("shot_id") or "") == shot_id and licence_row_repairable(row):
                    status = str(row.get("use_status") or "blocked")
                    fallback = str(row.get("fallback_required") or "").strip().lower() in {"true", "1", "yes"}
                    problem = f"licence register status {status!r}" + (", fallback required" if fallback else "")
                    out.append((index, shot, shot_id, problem))
                    break
        return out

    targets = _targets()
    if not targets:
        return [], None, []
    report = None
    for round_index in range(max(1, int(max_rounds))):
        if round_index:
            # Rebuild first: the fresh register verifies the previous round's
            # swaps, and only shots STILL blocked get the next attempt.
            report = build()
            targets = _targets()
            if not targets:
                break
        for index, shot, shot_id, problem in targets:
            record = {"shot": index, "shot_id": shot_id, "problem": problem,
                      "attempt": round_index + 1, "resolved": False, "replacement": None}
            try:
                new_media = replace(shot, problem, round_index + 1)
            except Exception as exc:
                print(f"  rights replacement {round_index + 1} for {shot_id} failed: "
                      f"{type(exc).__name__}: {exc}")
                new_media = None
            if new_media:
                shot["_media"] = new_media
                record["replacement"] = str(new_media.get("path"))
            records.append(record)
    # Final rebuild reports what still blocks after the last swap.
    report = build() if (report is None or _targets()) else report
    remaining = [shot_id for _i, _s, shot_id, _p in _targets()]
    for record in records:
        record["resolved"] = record["shot_id"] not in remaining
    return records, report, remaining


def _fallback_card(path, text, *, size, kicker, index, total, category, keywords=None):
    """Last-resort original explainer graphic (see core.explainer_cards)."""
    from core import explainer_cards
    if not explainer_cards.enabled():
        return False
    try:
        explainer_cards.render_card(path, text, size=size, kicker=kicker, index=index,
                                    total=total, category=category, keywords=keywords,
                                    channel=cfg.CHANNEL_NAME)
        return Path(path).is_file() and Path(path).stat().st_size > 1000
    except Exception as exc:
        print(f"WARNING: fallback explainer card could not be drawn: {exc}")
        return False


def _apply_fallback_gate(report_path, fallback_report):
    """Fold fallback-card usage into the quality report and the upload gate."""
    import json
    if not fallback_report.get("fallback_card_count"):
        return None
    try:
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    count, total = fallback_report["fallback_card_count"], fallback_report["visual_count"]
    message = (f"{count} of {total} visuals are locally generated fallback cards because no "
               "scene-matched image/footage provider responded.")
    report.setdefault("warnings", []).append(message)
    report["visual_fallback"] = fallback_report
    if report.get("status") == "PASS":
        report["status"] = "REVIEW"
    report["score"] = max(0, int(report.get("score", 100)) - (20 if fallback_report["status"] == "FAIL" else 8))
    if fallback_report["status"] == "FAIL":
        report["upload_blocked"] = True
        report["upload_block_reason"] = (
            message + f" This exceeds the allowed share ({fallback_report['max_share_allowed']:.0%}); "
            "upload is blocked until the visuals are replaced and a new review is completed.")
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"QUALITY WARNING: {message}")
    # The line printed by the technical check precedes this deduction; print the
    # final figures so the log agrees with quality_report.json and the database.
    print(f"Final video quality after the fallback-visual check: {report['status']} ({report['score']}/100)")
    return report


def _pick_music():
    """Use only local music with a provenance sidecar documenting its licence and URL.

    Unverified files are ignored; the renderer supplies an original generated score
    instead of silently using a track whose rights cannot be established.
    """
    import json
    candidates = list(cfg.MUSIC_DIR.glob("*.mp3")) + list(cfg.MUSIC_DIR.glob("*.wav"))
    eligible = []
    for path in candidates:
        sidecar = path.with_suffix(path.suffix + ".source.json")
        try:
            metadata = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else {}
        except (OSError, ValueError):
            continue
        has_licence = bool(metadata.get("licence") or metadata.get("license"))
        has_url = bool(metadata.get("licence_url") or metadata.get("license_url"))
        if has_licence and has_url:
            eligible.append(path)
    return random.choice(eligible) if eligible else None

def _local_clips():
    files = [p for p in cfg.CLIPS_DIR.iterdir() if p.suffix.lower() in (".mp4",".mov",".webm")]
    random.shuffle(files); return files

def _ts(s):
    cs = int(round(max(s,0)*100))
    return f"{cs//360000}:{(cs//6000)%60:02d}:{(cs//100)%60:02d}.{cs%100:02d}"

def _clean(s): return s.replace("{","(").replace("}",")")


def _scene_search_brief(beat: dict, keywords) -> str:
    """Build a compact, subject-led metadata query for archive and stock catalogues.

    Provider metadata is usually a short title/tag list, not a full description of
    the storyboard. Comparing it with a long cinematic brief dilutes real matches:
    a correct clip can share the subject but fail the 0.30 token-coverage gate.
    Keep only distinctive anchors; vision screening and the independent relevance
    and licence gates still decide whether a downloaded clip may be selected.
    """
    stop = {
        "the", "and", "for", "with", "from", "that", "this", "into", "about",
        "during", "before", "after", "while", "showing", "shows", "scene",
        "footage", "video", "documentary", "historical", "historic", "archival",
        "archive", "authentic", "genuine", "real", "period", "newsreel", "newsreels", "stock", "clip", "clips",
    }

    def terms(value, limit):
        result = []
        for word in re.findall(r"[A-Za-z0-9][A-Za-z0-9'-]*", str(value or "")):
            cleaned = word.strip("'-")
            if len(cleaned) < 3 or cleaned.lower() in stop or cleaned.lower() in {item.lower() for item in result}:
                continue
            result.append(cleaned)
            if len(result) >= limit:
                break
        return result

    # Prioritise the actual subject. Location and date are useful discriminators,
    # while keywords supply alternate names and concrete objects/actions.
    selected = []
    for group, (value, limit) in enumerate((
        (beat.get("subject", ""), 6),
        (" ".join(str(item) for item in (keywords or []) if str(item).strip()), 4),
        (beat.get("location", ""), 2),
        (beat.get("time_period", ""), 2),
    )):
        for token in terms(value, limit):
            # Preserve adjacent keyword phrases (for example "ASML EUV") even
            # when a subject term already occurs in that phrase.
            if group == 1 or token.lower() not in {item.lower() for item in selected}:
                selected.append(token)
    return " ".join(selected[:12])[:600]

def _generate_scene_image(prompt, path, *, category, search_query):
    """Keep provider search concise while retaining the full prompt for image generation.

    Stock-image providers use search_query; AI generation endpoints use the
    detailed prompt. Passing cinematic/narration wrappers to search APIs
    dilutes relevance and causes avoidable fallback cards.
    """
    return generate_image(prompt, path, category=category, search_query=search_query)


def _short_scene_search_brief(scene: dict) -> str:
    """Use the scene's visual direction and stock keywords, not narration prose."""
    keywords = scene.get("keywords") or []
    keyword_text = " ".join(str(item).strip() for item in keywords if str(item).strip())
    image = " ".join(str(scene.get("image") or "").split())
    if not image and not keyword_text:
        image = " ".join(str(scene.get("say") or "").split())
    return " ".join(part for part in (image, keyword_text) if part)[:400]

def _caption_style(preset, is_shorts):
    if is_shorts:
        styles = {
            # White, so the one accent word stands out. The side margins keep the words clear of
            # the buttons that the apps draw over the right edge; the bottom fifth stays free.
            "clean": "Style: Cap,Noto Sans,82,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,4,1,2,130,130,620,1",
            "karaoke": "Style: Cap,Noto Sans,104,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,1,0,0,0,100,100,0,0,1,10,4,2,130,130,640,1",
            "bold": "Style: Cap,Noto Sans,96,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,9,3,2,130,130,640,1",
        }
    else:
        styles = {
            "clean": "Style: Cap,Noto Sans,52,&H00FFFFFF,&H000000FF,&H00000000,&HC0000000,0,0,0,0,100,100,0,0,1,3,1,2,120,120,60,1",
            "karaoke": "Style: Cap,Noto Sans,66,&H0000FFFF,&H000000FF,&H00000000,&HC0000000,1,0,0,0,100,100,0,0,1,7,3,2,120,120,60,1",
            "bold": "Style: Cap,Noto Sans,58,&H00FFFFFF,&H000000FF,&H00000000,&HC0000000,0,0,0,0,100,100,0,0,1,5,2,2,120,120,60,1",
        }
    return styles.get(preset, styles["bold"])


def _ass_color(value, default="#FFD400"):
    """``#RRGGBB`` as the ``&HBBGGRR&`` that subtitles use."""
    text = str(value or "").strip()
    text = text if re.fullmatch(r"#[0-9A-Fa-f]{6}", text) else default
    return f"&H{text[5:7]}{text[3:5]}{text[1:3]}&".upper()


def _make_ass_shorts(items, hook, cta, total, labels, path, disclaimer, accents=None, word_times=None, accent_color=None, comparison_scenes=()):
    """Write the burned-in Shorts captions.

    ``accents`` names the word to colour in each caption. ``word_times`` holds the measured
    ``(start, end)`` of every spoken word of a scene; it is used when the caption shows exactly
    those words, and a caption with other words is spread over the scene.
    """
    T = total + TAIL
    ch_name = cfg.CHANNEL_NAME
    cap_style = _caption_style(cfg.SUBTITLE_PRESET, True)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W_S}
PlayResY: {H_S}
WrapStyle: 0

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
{cap_style}
Style: Hook,Noto Sans,88,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,8,3,8,90,90,300,1
Style: Label,Noto Sans,52,&H0000D7FF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,3,0,1,6,2,8,80,80,175,1
Style: End,Noto Sans,68,&H0000A5FF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,7,3,2,80,80,1000,1
Style: Mark,Noto Sans,38,&H66FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,2,0,1,2,0,7,50,50,48,1
Style: Disc,Noto Sans,32,&H99FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,1,0,1,3,0,2,130,130,400,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    header = _caption_fonts(header, hook, cta, *[text for _, _, text in items],
                            *[lbl for _, _, lbl in (labels or [])])
    lines = [f"Dialogue: 0,{_ts(0)},{_ts(T)},Mark,,0,0,0,,{ch_name}"]
    if disclaimer:
        lines.append(f"Dialogue: 0,{_ts(0)},{_ts(T)},Disc,,0,0,0,,For educational purposes only  |  Not investment advice")
    if hook:
        he = min(3.2, (items[0][1]+0.3) if items else 3.0)
        lines.append(f"Dialogue: 1,{_ts(0.1)},{_ts(he)},Hook,,0,0,0,,{{\\fad(250,350)}}{_clean(hook)}")
    for st, en, lbl in (labels or []):
        if lbl:
            lines.append(f"Dialogue: 1,{_ts(st+0.1)},{_ts(en-0.1)},Label,,0,0,0,,{{\\fad(220,220)}}{lbl}")
    color = _ass_color(accent_color)
    for index, (st, en, text) in enumerate(items):
        words = _clean(text).split()
        accented = edit_rhythm.accent_words(words, (accents or {}).get(index, ""))
        shown = [f"{{\\c{color}}}{word}{{\\c&HFFFFFF&}}" if number in accented else word
                 for number, word in enumerate(words)]
        spoken = (word_times or {}).get(index) or []
        groups = [range(first, min(first + 2, len(words))) for first in range(0, len(words), 2)]
        if len(spoken) == len(words):
            begins = [max(st, spoken[group[0]][0]) for group in groups]
        else:
            # A translated caption is spread over the speech, not over the beat of silence after it.
            weights = [max(len(" ".join(words[number] for number in group)), 1) for group in groups]
            speech = max((spoken[-1][1] if spoken else en) - st, 0.2)
            begins = [st + speech * sum(weights[:number]) / sum(weights) for number in range(len(groups))]
        for group, begin, finish in zip(groups, begins, [*begins[1:], max(en, st+0.2)]):
            part = " ".join(shown[number] for number in group)
            if index in comparison_scenes:
                part = r"{\an2\pos(540,1480)}" + part
            lines.append(f"Dialogue: 0,{_ts(begin)},{_ts(finish)},Cap,,0,0,0,,{{\\fscx85\\fscy85\\t(0,110,\\fscx100\\fscy100)}}{part}")
    if cta:
        lines.append(f"Dialogue: 1,{_ts(max(total-1.4,0))},{_ts(T)},End,,0,0,0,,{{\\fad(300,200)}}{_clean(cta)}")
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def _visible_spans(total, quiet_windows):
    """[0, total] minus the quiet windows, as (start, end) spans of at least 0.2 s."""
    spans, cursor = [], 0.0
    for start, end in sorted((max(0.0, float(a)), min(float(total), float(b))) for a, b in quiet_windows or []):
        if end <= start:
            continue
        if start - cursor >= 0.2:
            spans.append((cursor, start))
        cursor = max(cursor, end)
    if float(total) - cursor >= 0.2:
        spans.append((cursor, float(total)))
    return spans


def _make_ass_longform(timings, sections, total, path, disclaimer, quiet_windows=None):
    """Write documentary captions.

    ``quiet_windows`` are (start, end) spans occupied by full-screen title slates.
    The slate already carries the chapter title, so the watermark, disclaimer and
    section label are held back there instead of being drawn over its text.
    """
    T = total + 1.5
    cap_style = _caption_style(cfg.SUBTITLE_PRESET, False)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W_L}
PlayResY: {H_L}
WrapStyle: 1

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
{cap_style}
Style: Lower,Noto Sans,46,&H00FFFFFF,&H000000FF,&H000000FF,&HC0000014,1,0,0,0,100,100,2,0,1,3,2,7,80,80,80,1
Style: Mark,Noto Sans,24,&H66FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,7,40,40,22,1
Style: Disc,Noto Sans,24,&H99FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,9,80,80,22,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    header = _caption_fonts(header, *[text for _, _, text in timings],
                            *[sec.get("subtitle_title", sec.get("title", "")) for sec in sections])
    quiet = [(float(a), float(b)) for a, b in (quiet_windows or []) if float(b) > float(a)]
    lines = []
    for span_start, span_end in _visible_spans(T, quiet):
        lines.append(f"Dialogue: 0,{_ts(span_start)},{_ts(span_end)},Mark,,0,0,0,,{cfg.CHANNEL_NAME}")
        if disclaimer:
            lines.append(f"Dialogue: 0,{_ts(span_start)},{_ts(span_end)},Disc,,0,0,0,,For educational purposes only  |  Not investment advice")
    for sec in sections:
        st = sec.get("_start", 0)
        label = sec.get("subtitle_title", sec.get("title", ""))[:40]
        if any(a - 0.05 <= st + 0.2 < b for a, b in quiet):
            continue  # a title slate is on screen and already shows this heading
        if label:
            lines.append(f"Dialogue: 1,{_ts(st+0.2)},{_ts(st+3.5)},Lower,,0,0,0,,{{\\fad(300,400)}}{label}")
    for st, en, text in timings:
        words = _clean(text).split()
        chunks = [" ".join(words[i:i+3]) for i in range(0, len(words), 3)]
        weights = [max(len(part), 1) for part in chunks]
        total_weight = sum(weights)
        cursor = st
        span = max(en-st, 0.2)
        for part, weight in zip(chunks, weights):
            duration = span * weight / total_weight
            lines.append(f"Dialogue: 0,{_ts(cursor)},{_ts(cursor+duration)},Cap,,0,0,0,,{part}")
            cursor += duration
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def _visual_beats_for_section(section, category="general"):
    from core.documentary_storyboard import plan_section_visuals
    planned = plan_section_visuals(section, category)
    beats = []
    for item in planned[:10]:
        # Preserve the original concise prompt for legacy string storyboards;
        # structured visual beats receive the full production prompt.
        is_structured = bool(item.get("_structured_input"))
        prompt = str((item.get("production_prompt") if is_structured else item.get("visual_prompt")) or item.get("visual_prompt") or "").strip()
        anchor = str(item.get("narration_anchor") or item.get("anchor") or "").strip()
        keywords = item.get("search_queries") or item.get("keywords") or section.get("keywords") or []
        beat = {
            "prompt": prompt, "anchor": anchor, "narration_anchor": anchor,
            "keywords": [str(k).strip() for k in keywords if str(k).strip()][:8],
            "visual_type": item.get("visual_type", "stock"),
            "subject": item.get("subject", ""), "location": item.get("location", ""),
            "time_period": item.get("time_period", ""),
            "shot_size": item.get("shot_size", "medium or wide establishing shot"),
            "camera_movement": item.get("camera_movement", ""),
            "visual_guardrail": item.get("visual_guardrail", ""),
            "source_refs": item.get("source_refs", []),
            "claim_refs": item.get("claim_refs", section.get("claim_refs", [])),
            "chart_spec": item.get("chart_spec"),
            "timeline_events": item.get("timeline_events", []),
            "on_screen_text": item.get("on_screen_text", ""),
            "sound_design": item.get("sound_design", ""),
            "sfx": item.get("sfx", ""),
            **{k: item[k] for k in ("transition", "tracking", "role", "narration_passage", "diagram_type", "lunar_view", "phase_range", "comparison_spec", "kpi_spec", "lower_third_spec") if k in item},
            "map_spec": item.get("map_spec"),
        }
        from core.documentary_visual_production import route_visual_beat
        beat["category"] = category
        beats.append(route_visual_beat(beat, category))
    return beats


def _visual_beat_durations(narration, beats, section_duration):
    import re
    words = list(re.finditer(r"\S+", narration or ""))
    count = len(words)
    if not count or len(beats) == 1:
        return [section_duration / len(beats)] * len(beats)
    positions, search_from = [], 0
    for beat in beats:
        anchor = beat.get("anchor", "").strip()
        pos = (narration or "").casefold().find(anchor.casefold(), search_from) if anchor else -1
        if pos < 0: positions.append(None)
        else:
            positions.append(min(sum(1 for match in words if match.start() < pos), count - 1))
            search_from = pos + len(anchor)
    if any(pos is None for pos in positions) or positions != sorted(positions):
        positions = [round(i * count / len(beats)) for i in range(len(beats))]
    else: positions[0] = 0
    positions = [max(0, min(int(pos), count - 1)) for pos in positions]
    durations = []
    for i, start in enumerate(positions):
        end = positions[i + 1] if i + 1 < len(positions) else count
        durations.append(section_duration * max(1, end-start) / count)
    durations[-1] += section_duration - sum(durations)
    return durations


def _slate_budget(section_seconds, consumed_seconds, visual_durations, minimum_visual_seconds=1.0):
    """Length of a chapter slate and the visual durations that fit after it.

    ``consumed_seconds`` is the part of the chapter already filled (a presenter
    intro).  Slate plus visuals always equals what is left of the chapter, so the
    picture track stays the same length as that chapter's narration.  Returns
    ``(0.0, visual_durations)`` when there is no room for a slate.
    """
    section = max(float(section_seconds), 0.0)
    available = max(section - max(float(consumed_seconds), 0.0), 0.0)
    durations = [max(float(value), 0.0) for value in visual_durations]
    title = min(2.4, section * 0.12)
    planned = sum(durations)
    if title < 1.5 or planned <= 0 or available - title < minimum_visual_seconds:
        return 0.0, durations
    scale = (available - title) / planned
    return title, [value * scale for value in durations]


def _timeline_drift(shot_timeline, sections):
    """Largest gap, in seconds, between a chapter's shots and its narration length."""
    worst = 0.0
    for index, sec in enumerate(sections):
        shots = [shot for shot in shot_timeline if shot.get("_chapter_index", None) == index]
        if not shots:
            continue
        placed = sum(max(float(shot.get("_dur") or 0.0), 0.0) for shot in shots)
        worst = max(worst, abs(placed - float(sec.get("_dur") or 0.0)))
    return worst


def _quality_check(job_id, video_path, subtitle_path, build_dir, documentary=False, body_seconds=None):
    """Run required post-render QA; fail closed when inspection fails or cannot run.

    ``body_seconds`` is the programme length before an appended credit slate, so
    the slate is not reported as black, silent footage.
    """
    try:
        from core.quality import inspect_video, write_report
        options = {"profile": "longform"} if documentary else {}
        if body_seconds:
            options["body_seconds"] = float(body_seconds)
        report = inspect_video(video_path, subtitle_path=subtitle_path, **options)
        if documentary:
            from core.audio_quality import inspect_audio
            audio_report = inspect_audio(video_path, **({"body_seconds": float(body_seconds)} if body_seconds else {}))
            write_report(audio_report, Path(build_dir) / "audio_quality_report.json")
            report["audio_mastering"] = audio_report
            if audio_report.get("status") == "FAIL":
                report["issues"].extend(
                    f"Audio mastering: {message}" for message in audio_report.get("issues", [])
                )
                report["status"] = "FAIL"
                report["score"] = max(0, report["score"] - 20 * max(1, len(audio_report.get("issues", []))))
            elif audio_report.get("status") in {"REVIEW", "ERROR"}:
                report["warnings"].extend(
                    f"Audio mastering: {message}"
                    for message in (audio_report.get("warnings") or audio_report.get("issues") or [])
                )
                if report["status"] == "PASS":
                    report["status"] = "REVIEW"
                report["score"] = max(0, report["score"] - 8 * max(1, len(audio_report.get("warnings", []))))
        report_path = write_report(report, Path(build_dir) / "quality_report.json")
        # Diagram stage 7 (independent QA), editing-defect gate: frozen
        # segments and flash frames are obvious editing defects and are
        # measured for both Shorts and documentary renders here. The scan
        # fails closed; defects fold into the report below and block the
        # render like any other QA failure.
        from core.editing_defect_qa import scan as scan_editing_defects
        import json as _json
        timing = Path(build_dir) / "scene_timing.json"
        defect_report = scan_editing_defects(
            video_path, scene_timing=timing if not documentary and (timing.exists() or timing.is_symlink()) else None)
        (Path(build_dir) / "editing_defect_qa.json").write_text(
            _json.dumps(defect_report, indent=2, sort_keys=True), encoding="utf-8")
        report["editing_defects"] = {"status": defect_report["status"],
                                     "issue_count": len(defect_report["issues"])}
        for issue in defect_report["issues"]:
            report["issues"].append(f"Editing defect: {issue}")
        if defect_report["status"] == "FAIL":
            report["status"] = "FAIL"
            report["score"] = max(0, int(report.get("score", 100)) - 5 * len(defect_report["issues"]))
        report_path = write_report(report, Path(build_dir) / "quality_report.json")
        update_video(job_id, quality_report_path=str(report_path),
                     quality_score=report["score"], quality_status=report["status"])
        print(f"Video quality check: {report['status']} ({report['score']}/100)")
        for warning in report.get("warnings", []):
            print(f"QUALITY WARNING: {warning}")
        for issue in report.get("issues", []):
            print(f"QUALITY ERROR: {issue}")
        if report.get("status") == "FAIL":
            raise RuntimeError(
                "Video quality inspection failed; refusing to mark this render complete. "
                + "; ".join(str(item) for item in report.get("issues", []))
            )
    except Exception as exc:
        if isinstance(exc, RuntimeError) and "Video quality inspection failed" in str(exc):
            raise
        print(f"Video quality inspection could not complete: {exc}")
        raise RuntimeError(
            "Required video quality inspection could not complete; refusing an unverified render."
        ) from exc


def _short_scene_visual(index, scene, scenes, script, bd, used_ids, state):
    """Prefer relevant real footage, then optional AI video, then scene-matched stills."""
    img_p = bd / f"img{index}.jpg"
    clip_p = bd / f"raw{index}.mp4"
    card_p = bd / f"card{index}.jpg"
    keywords = scene.get("keywords") or [str(scene.get("say", ""))[:100]]
    scene_search_prompt = _short_scene_search_brief(scene)
    scene_prompt = (
        "Create a visual that directly illustrates this exact spoken narration. "
        "Do not use unrelated generic filler. Spoken line: "
        + str(scene.get("say", "")) + ". Visual direction: "
        + str(scene.get("image") or scene.get("say", ""))
        + ". 9:16 cinematic documentary image, accurate subject and action, no text or logos."
    )

    # News should feel like news: try relevant, licensed moving footage before
    # spending time on still-image generation. The footage selector enforces
    # relevance, licence and media validation; it is never allowed to invent
    # footage of a specific event.
    if fetch_clip(keywords, clip_p, used_ids, scene_prompt=scene_search_prompt):
        return {"type": "video", "path": clip_p, "provider": "stock"}

    has_local_video_model = bool(os.getenv("OPENVINO_LTX_MODEL_DIR", "").strip())
    if has_local_video_model and not state["ai_video_failed"]:
        if generate_ai_video(scene_prompt, clip_p, aspect_ratio="9:16", budget_dir=bd):
            return {"type": "video", "path": clip_p, "provider": "ai_video"}
        state["ai_video_failed"] = True

    # After repeated consecutive failures the image provider is down or rate
    # limited: stop paying its retry/back-off cost for every remaining scene.
    # Probe periodically after the circuit opens; a transient outage must not
    # permanently disable the provider for the rest of the video.
    circuit_open = state["image_failures"] >= state["image_failure_limit"]
    probe_due = index >= state.get("image_next_probe", index + 3)
    if not circuit_open or probe_due:
        # Transient free-provider timeouts are common. Retry the exact scene before
        # falling back to a graphic card; each retry keeps the same subject and
        # changes only the composition request, never substitutes unrelated imagery.
        retries = max(0, min(3, int(os.getenv("SHORTS_IMAGE_GENERATION_RETRIES", "2") or 2)))
        if circuit_open:
            retries = 0  # one half-open probe, not a full retry burst
        for attempt in range(retries + 1):
            retry_prompt = scene_prompt if attempt == 0 else (
                scene_prompt + " Alternate cinematic camera angle and composition; preserve the exact subject, "
                "scientific accuracy, and action from the original direction."
            )
            if generate_image(retry_prompt, img_p, category=script.get("category", "general"),
                              search_query=scene_search_prompt):
                state["image_failures"] = 0
                if attempt:
                    record_repair(bd, stage="shorts_media",
                                  defect="scene image generation failed on first attempt",
                                  root_cause="transient image-provider failure",
                                  strategy="same_scene_retry",
                                  outcome="repaired", scene=index + 1, attempt=attempt)
                return {"type": "image", "path": img_p, "provider": "image"}
            if attempt < retries:
                time.sleep(min(2 * (attempt + 1), 5))
        state["image_failures"] += 1
        if state["image_failures"] >= state["image_failure_limit"]:
            state["image_next_probe"] = index + 3
            print("  image provider circuit open; probing again after three scenes.")
    card_text = " ".join(str(scene.get(key) or "") for key in ("label", "caption", "say")).strip()
    # The scene label is already burned in by the caption track; no kicker here.
    if _fallback_card(card_p, card_text, size=(W_S, H_S), kicker="",
                      index=index, total=len(scenes), category=script.get("category", "general"),
                      keywords=None):
        print(f"  scene {index + 1}: no provider responded; using a disclosed explainer card.")
        record_repair(bd, stage="shorts_media",
                      defect="no scene-matched visual from any provider",
                      root_cause="image providers exhausted bounded retries",
                      strategy="disclosed_explainer_card",
                      outcome="repaired", scene=index + 1)
        return {"type": "image", "path": card_p, "provider": "fallback_card"}
    record_repair(bd, stage="shorts_media",
                  defect="no scene-matched visual from any provider",
                  root_cause="image providers and card fallback both failed",
                  strategy="disclosed_explainer_card",
                  outcome="escalated", scene=index + 1)
    raise RuntimeError(
        f"No scene-matched visual was available for Shorts scene {index + 1}. "
        "Image generation and relevant stock search both failed; refusing to insert unrelated footage. "
        "Retry later or configure a working image provider/Pixabay key."
    )


def _plan_short_edit(script, texts, starts, lens, media, timings, total):
    """Cuts, sound cues and word times of a Short, from its measured narration."""
    from core.sound_effects import cues_for, spaced
    kind = edit_rhythm.SHORT
    words = " ".join(texts).split()
    clock = edit_rhythm.WordClock.measured(timings, total).fit(len(words))
    silences = edit_rhythm.pause_windows(clock, edit_rhythm.authored_pauses(script, kind))
    candidates = edit_rhythm.cut_candidates(words, clock)
    limits = edit_rhythm.hold_limits(kind)
    from core.studio_feedback import pacing, direct
    weak = pacing("shorts")
    edits, word_times, first, wanted, pictures = [], {}, 0, [], []
    for index, (text, start, length, item) in enumerate(zip(texts, starts, lens, media)):
        # Cards and animations hold text: they are shown whole.
        picture = "graphic" if item.get("provider") not in {"stock", "ai_video", "image"} else (
            "still" if item["type"] == "image" else "clip")
        pictures.append(picture)
        edit = edit_rhythm.segment_edit(start, start + length, index, picture, limits, candidates, silences)
        edits.append(direct(edit, picture, text, index, start, length, total, weak))
        count = len(text.split())
        word_times[index] = [(clock.start_of(number), clock.end_of(number)) for number in range(first, first + count)]
        first += count
        scene = script["scenes"][index]
        asked = scene.get("sfx")
        wanted += cues_for(asked, start, length) or ([(start, "whoosh")] if index and not asked else [])
    # One depth move per Short, on the first suitable still. It is the most
    # expensive framing to render, so it stays a chosen moment, not a habit.
    for index, picture in enumerate(pictures):
        if picture == "still" and lens[index] >= 3.0:
            edits[index] = edit_rhythm.with_parallax(edits[index], lens[index])
            break
    kept = spaced(wanted)
    sfx = [[] for _ in texts]
    for time, name in kept:
        index = max(number for number, start in enumerate(starts) if start <= time + 0.01)
        sfx[index].append({"at": time, "sound": name})
    return {"edits": edits, "sfx": sfx, "word_times": word_times}


def build_shorts(script: dict, job_id: int, build_dir: Path = None, language: str = "english", voice_gender: str = "male") -> Path:
    """Build a 9:16 Shorts video from a scene-based script.

    Stages are checkpointed in ``build/job_<id>/checkpoint.json``; re-running the
    same job after a failure reuses the narration and every visual already made.
    """
    from core.editor_shorts import FADE as short_fade, render as shorts_render
    import json
    bd = Path(build_dir) if build_dir else (cfg.BUILD_DIR / f"job_{job_id}")
    bd.mkdir(parents=True, exist_ok=True)
    scenes = script.get("scenes", [])
    if not scenes:
        raise ValueError("Shorts script must contain at least one scene.")
    if any(not str(sc.get("say", "")).strip() for sc in scenes):
        raise ValueError("Every Shorts scene must contain non-empty narration in its say field.")
    cat = script.get("category", "")
    disclaimer = cat in ("finance", "markets", "money")
    short_pipeline = "news" if str(script.get("format") or cat or "").lower() in {"news", "news_short", "current_affairs"} else "shorts"
    if short_pipeline == "news":
        from core.db import get_video
        from core.recovery import revalidate_news_render
        row = get_video(job_id)
        if row and row.get("pipeline") == "daily_news_auto":
            revalidate_news_render(row, bd, script, language)
        checkpoint = Checkpoint(job_id, bd, content_type="news_short")
    else:
        checkpoint = Checkpoint(job_id, bd, content_type="general_short")
    (bd / "script.json").write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    # Phase 7 (factual accuracy): Shorts claim-level traceability evidence.
    # Structurally invalid citations refuse the script before any narration;
    # the report records the honest method (structural_traceability_v1).
    from core.shorts_claims import write_claim_report
    write_claim_report(bd, script)
    # Resolve and persist one project-wide visual style bible shared by General
    # Shorts and Daily News Shorts (same architecture as build_longform).
    from core.visual_style_bible import resolve_style_bible
    _short_pd = script.get("project_details") if isinstance(script.get("project_details"), dict) else {}
    style_bible = resolve_style_bible(
        topic=str(script.get("title") or script.get("topic") or ""),
        category=str(cat or ""),
        pipeline=short_pipeline,
        brand_colors=_short_pd.get("brand_colors"),
        style_override=script.get("visual_style") or script.get("style"),
    )
    (bd / "visual_style_bible.json").write_text(
        json.dumps(style_bible, ensure_ascii=False, indent=2, default=list), encoding="utf-8"
    )
    update_video(job_id, status="building", error=None)

    try:
        # Voice
        scene_texts = [str(sc.get("say", "")) for sc in scenes]
        full_text = " ".join(scene_texts)
        from core.production_speech import format_settings
        with format_settings("daily_news" if short_pipeline == "news" else "general_shorts", language):
            voice_path, timings = _voice_stage(checkpoint, full_text, bd, language, voice_gender,
                                               breaks=edit_rhythm.voice_breaks(script, edit_rhythm.SHORT))
        voice_binding = _bind_voice_inputs(bd, voice_path, full_text, language, timings, "standard_short", script)
        total = _media_seconds(voice_path)
        # Packaging runs only after a finished video exists (see write_final_package below).
        package_timings, package_total = timings, total

        # Scene timing follows the measured narration, not an equal split, so
        # each visual and caption changes when its sentence is actually spoken.
        from core.timing import align_units
        n = len(scenes)
        used_ids = set()
        from core import footage_report, footage_sources
        footage_sources.reset_run_state()
        footage_run = footage_report.begin_run(f"short job {job_id}")
        T = total + TAIL
        spans = align_units(scene_texts, timings, total)
        starts = [span[0] for span in spans]
        lens = [span[1] - span[0] for span in spans]
        lens[-1] += TAIL
        cuts = starts[1:]
        (bd / "scene_timing.json").write_text(json.dumps([
            {"scene": i + 1, "start": round(starts[i], 3), "duration": round(lens[i], 3),
             "say": scene_texts[i]} for i in range(n)
        ], ensure_ascii=False, indent=2), encoding="utf-8")
        prepared_inputs = _digest_render_inputs({"scene_timing_sha256": bd / "scene_timing.json"})

        # Visuals (each scene is its own resumable stage)
        media = []
        state = {"ai_video_failed": False, "image_failures": 0,
                 "image_failure_limit": max(1, int(os.getenv("IMAGE_PROVIDER_FAILURE_LIMIT", "2")))}
        for i, sc in enumerate(scenes):
            visual_policy = {name: os.getenv(name, "") for name in
                             ("STUDIO_MOTION_ENGINE", "PV2_ANIMATION_MODE", "FREE_ONLY_MODE", "AI_VIDEO_MODE", "AI_VIDEO_ENABLED",
                              "AI_VIDEO_PROVIDER", "OPENVINO_LTX_MODEL_DIR",
                              "SHORTS_IMAGE_GENERATION_RETRIES", "IMAGE_PROVIDER_FAILURE_LIMIT")}
            for key in ("STUDIO_OSM_NODE", "STUDIO_MEDIA_MANIFEST", "STUDIO_POLYHAVEN_HDRI"):
                filename = os.getenv(key)
                if filename:
                    from core.review_contract import sha256_file
                    visual_policy[key] = sha256_file(Path(filename)) if Path(filename).is_file() else "missing"
            if os.getenv("STUDIO_MEDIA_PROJECT"):
                visual_policy["media_project"] = os.environ["STUDIO_MEDIA_PROJECT"]
            if visual_policy["STUDIO_MOTION_ENGINE"]:
                from core.browser_motion import template_digest
                visual_policy["template_digest"] = template_digest()
            from core.transformer_motion import plan as transformer_plan
            view = transformer_plan(script, sc) if short_pipeline != "news" else None
            if view:
                visual_policy["transformer_view"] = view
            signature = stable_hash("short-visual-v6", sc, i, len(scenes), cat, visual_policy,
                                    style_bible, lens[i] + short_fade)
            record = checkpoint.get(f"visual_{i}") or {}
            stored = record.get("result") or {}
            was_card = stored.get("provider") == "fallback_card"
            retry_cards = os.getenv("RETRY_FALLBACK_CARDS_ON_RESUME", "1").strip().lower() in {"1", "true", "yes"}

            def acquire(i=i, sc=sc):
                # Each attempt has a fresh directory: a stale sidecar must not
                # become the provenance of a newly acquired file with the same name.
                attempt_dir = _new_visual_attempt_dir(bd, f"scene-{i + 1:03d}-")
                # Daily News and generic/physics Shorts share this renderer.
                # Only explicitly diagram/animation scenes with a supported,
                # positively stated concept are routed to Manim or Blender.
                from core.animation_integration import render_animation
                animation = render_animation(
                    narration=sc.get("say", ""),
                    visual_type=sc.get("visual_type") or sc.get("asset_type") or sc.get("kind", ""),
                    visual_prompt=sc.get("image") or sc.get("visual_prompt", ""),
                    output_dir=attempt_dir, scene_id=f"short_{i + 1:03d}",
                    duration_seconds=lens[i] + short_fade,
                    content_type="physics_short",
                )
                if animation:
                    return {"type": animation["type"], "path": str(animation["path"]),
                            "provider": animation["provider"]}
                # Route explicit editorial graphics (maps, charts, timelines, KPIs,
                # comparisons, lower thirds) through the shared 9:16 graphic engine
                # using this build's persistent visual style bible.
                from core.graphic_scenes import render_graphic_scene
                graphic = sc
                if view:
                    graphic = dict(sc, visual_type="diagram", diagram_type="transformer",
                                   transformer_view=view, visual_prompt=sc["say"])
                graphic_path = render_graphic_scene(
                    graphic, lens[i] + short_fade, attempt_dir, f"short_gfx_{i + 1:03d}",
                    style=style_bible, vertical=True,
                )
                if graphic_path:
                    return {"type": "video", "path": str(graphic_path),
                            "provider": "graphic_scene"}
                item = _short_scene_visual(i, sc, scenes, script, attempt_dir, used_ids, state)
                return {"type": item["type"], "path": str(item["path"]), "provider": item["provider"]}

            if was_card and retry_cards and record.get("status") == "done":
                # A resumed job gets another chance to replace a fallback card.
                checkpoint.mark(f"visual_{i}", "stale", input_hash="retry-card")
            item = checkpoint.run(
                f"visual_{i}", acquire, input_hash=signature,
                files_from_result=lambda result: _checkpoint_visual_files(result["path"], bd),
            )
            media.append({"type": item["type"], "path": Path(item["path"]), "provider": item.get("provider")})

        from core import explainer_cards
        fallback_report = explainer_cards.write_fallback_report(
            bd, [item["path"] for item in media], explainer_cards.max_share(0.5))

        # Something changes every one to two seconds, on the voice. A scene keeps its one
        # recorded picture and is reframed inside it, so the asset and rights records hold.
        edit_plan = _plan_short_edit(script, scene_texts, starts, lens, media, timings, total)

        # Apply deterministic camera/lens shot planning to every visual; local metadata only.
        short_shots = [{
            "visual_prompt": str(scene.get("image") or scene.get("say") or ""),
            "narration": str(scene.get("say") or ""),
            "camera_movement": str(scene.get("camera_movement") or "slow controlled push-in"),
            "shot_size": str(scene.get("shot_size") or "medium"),
            "visual_guardrail": "Match the spoken line; no unrelated filler or fabricated evidence.",
            "cinema_settings": {**(scene.get("cinema_settings") or {}), **({"edit": edit} if edit else {})},
        } for scene, edit in zip(scenes, edit_plan["edits"])]
        planned_short_shots = plan_cinematic_shots(short_shots, defaults={"aspect_ratio": "9:16"})
        for media_item, planned_shot in zip(media, planned_short_shots):
            media_item["cinema_settings"] = planned_shot["cinema_settings"]
            media_item["cinematic_prompt"] = planned_shot["cinematic_prompt"]
        for media_item, cues, scene in zip(media, edit_plan["sfx"], script["scenes"]):
            media_item.update({k: scene[k] for k in ("transition", "tracking", "role") if k in scene})
            media_item["sfx"] = cues
        write_cinematic_shot_plan(short_shots, bd / "cinematic_shot_plan.json", defaults={"aspect_ratio": "9:16"})

        # The review package needs the exact render inputs and their provenance;
        # never continue with an old or missing manifest after a failed write.
        from core.asset_manifest import _sidecar, write_shorts_asset_manifest
        write_shorts_asset_manifest(bd, scenes, media)
        _verify_short_visuals(bd, media)
        # Phase 7 (visual relevance): deterministic per-scene relevance
        # evidence in the scorecard's semantic_qa shape; failures are
        # recorded per scene for the reviewer (and measured by the
        # scorecard) instead of being invisible.
        try:
            from core.visual_relevance_qa import write_report as write_relevance_report
            relevance = write_relevance_report(bd, scenes)
            weak = [row for row in relevance["rows"] if not row["relevant"]]
            if weak:
                print(f"VISUAL RELEVANCE WARNING: {len(weak)} of {len(scenes)} scenes "
                      "have no subject-token overlap between the scene brief and the "
                      "chosen asset's metadata; recorded in semantic_qa.json for review.")
        except Exception as exc:
            print(f"Visual relevance evidence unavailable (recorded, not fatal): "
                  f"{type(exc).__name__}: {exc}")
        prepared_inputs.update(_digest_render_inputs({
            "asset_manifest_sha256": bd / "asset_manifest.json", "licences_sha256": bd / "licenses.csv",
            "credits_sha256": bd / "credits.txt"}))

        # Captions
        caption_items = []
        for i, sc in enumerate(scenes):
            st = starts[i]; en = starts[i] + lens[i] - (TAIL if i == n - 1 else 0.0)
            cap = sc.get("caption", sc.get("say",""))
            caption_items.append((st, en, cap))

        # The graphic already has its own display headline at the label position.
        labels = [(starts[i], starts[i]+lens[i],
                   "" if media[i].get("provider") == "graphic_scene" else sc.get("label", ""))
                  for i, sc in enumerate(scenes)]
        hook = script.get("hook","")
        if (scenes and scenes[0].get("bulletin_layout") == "lead"
                and media[0].get("provider") == "graphic_scene"
                and hook == scenes[0].get("on_screen_text")):
            hook = ""  # The headline is already the opening graphic.
        cta = str(script.get("cta") or os.getenv("SHORTS_CTA", "").strip()
                  or "Follow for more engineering and science videos")
        if str(script.get("ending") or "").strip().lower() == "loop":
            cta = ""                     # the last line leads back into the first; nothing may cover it
        from core.subtitle_translation import shorts_subtitle_language, translate_short_subtitles
        # Mission 02 item 7: the spoken language is passed down so a Hinglish
        # short can caption itself in Hinglish without lifting the channel policy.
        subtitle_target = shorts_subtitle_language(
            os.getenv("SHORTS_SUBTITLE_LANGUAGE", "english"), spoken_language=language)
        caption_items, labels, hook, cta, subtitle_report = translate_short_subtitles(
            caption_items, labels, hook, cta, target_language=subtitle_target,
            source_language=language)
        (bd / "subtitle_translation.json").write_text(
            json.dumps(subtitle_report, ensure_ascii=False, indent=2), encoding="utf-8")
        ass = bd / "subs.ass"
        _make_ass_shorts(caption_items, hook, cta, total, labels, ass, disclaimer,
                         accents={i: str(sc.get("accent") or "") for i, sc in enumerate(scenes)},
                         word_times=edit_plan["word_times"],
                         comparison_scenes={i for i, scene in enumerate(scenes)
                                            if scene.get("visual_type") == "comparison"
                                            and media[i].get("provider") == "graphic_scene"
                                            and not _sidecar(Path(media[i]["path"])).get("motion_engine")},
                         accent_color=(script.get("design") or {}).get("accent"))
        from core import speech_cues
        speech_cues.refine(ass, speech_cues.measure(bd, voice_path, language, total), _ts)
        try:
            from core.subtitles_export import write_sidecars
            sidecar_language = "en" if subtitle_target == "english" else str(language).lower()
            write_sidecars(caption_items, bd, "captions", sidecar_language)
        except Exception as exc:
            if os.getenv("STUDIO_PRODUCTION_NARRATION"):
                raise
            print(f"WARNING: SRT/VTT caption sidecars could not be written: {exc}")

        # Mission 02: burned-in captions are one of the five stages the shared
        # contract treats as a safety spine, yet only the documentary path recorded
        # it. Mark it here from the artifacts that genuinely exist: mark() refuses
        # to store "done" when a declared output is missing or empty, so the ledger
        # cannot claim a timeline this build did not write.
        checkpoint.mark("subtitles", "done", files=[ass.name, "subtitle_translation.json"],
                        result={"caption_language": subtitle_target,
                                "narration_language": language,
                                "caption_lines": len(caption_items),
                                "mode": subtitle_report.get("mode")})

        # Render
        music = _pick_music()
        cfg.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out = cfg.OUTPUT_DIR / f"shorts_{job_id}.mp4"
        if footage_run.scenes:
            try:
                footage_run.write(bd)
            except OSError as exc:
                print(f"WARNING: footage provider report could not be written: {exc}")
        checkpoint.mark("render", "running")
        short_identity_path = _render_verified_short(
            media, lens, cuts, bd, voice_path, ass, total, out, music, shorts_render,
            voice_binding, prepared_inputs)
        checkpoint.mark("render", "done", files=[str(out), str(short_identity_path)])
        _quality_check(job_id, out, ass, bd)
        if os.getenv("STUDIO_SHORTS_FRAME_REVIEW") == "1":
            from core.delivery_review import screen_short
            screen_short(out, bd, scenes, starts, lens)
        if os.getenv("STUDIO_REVIEW_MODELS"):
            from core.local_evidence import inspect as review_models
            review_models(out, bd, zip(starts, lens, scene_texts))
        # Machine-measured audio evidence is required by the autonomous private-release gate.
        # This does not claim a human listening review; it measures loudness, true peak,
        # clipping and long silences independently of the video-level QA report.
        try:
            from core.audio_quality import inspect_audio
            audio_report = inspect_audio(out)
        except Exception as exc:
            audio_report = {"status": "FAIL", "issues": [
                f"Automated audio metering could not complete: {type(exc).__name__}: {str(exc)[:300]}"],
                "warnings": [], "human_review_status": "pending"}
        (bd / "audio_quality_report.json").write_text(
            json.dumps(audio_report, ensure_ascii=False, indent=2), encoding="utf-8")
        gated = _apply_fallback_gate(bd / "quality_report.json", fallback_report)
        if gated:
            update_video(job_id, quality_score=gated["score"], quality_status=gated["status"])
        # Review metadata and measured scene chapters BEFORE packaging, so
        # the §23 audit sees the complete package. Chapters are the measured
        # scene starts from the voice timings, never estimates; the
        # description/sources come from the script contract (Engine A).
        try:
            chapter_rows = []
            for row in (package_timings or []):
                chapter_rows.append({
                    "timestamp": round(float(row[0]), 3),
                    "label": str(row[2] if len(row) > 2 else "")[:80],
                })
            release_metadata = {
                "title": str(script.get("title") or "").strip(),
                "description": str(script.get("description") or "").strip(),
                "tags": script.get("hashtags") or [],
                "sources": script.get("sources") or [],
                "claims": script.get("claims") or [],
                "chapter_timestamps": chapter_rows,
            }
            (bd / "release_metadata.json").write_text(
                json.dumps(release_metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            print(f"WARNING: Shorts release metadata could not be written: {exc}")
        # Create topic-based thumbnail options automatically; no MP4 download
        # is needed. Generated BEFORE the final package audit, which counts
        # the thumbnail files (run 51770558362: audit ran first and reported
        # thumbnails missing although the generator produced them later).
        try:
            from core.thumbnail import generate_topic_variants
            thumb_dir = bd / "thumbnails"
            thumbs = generate_topic_variants(script.get("title", "New video"), script, thumb_dir,
                                             channel=cfg.CHANNEL_NAME)
            update_video(job_id, thumb_path=str(thumbs[0]))
        except Exception as exc:
            print(f"Thumbnail generation skipped: {exc}")
        # Package only a finished, probed video; the audit then sees the real final MP4.
        try:
            from core.production_package import write_final_package
            write_final_package(bd, script, edit_rhythm.SHORT, out,
                                timings=package_timings, total=package_total)
        except Exception as exc:                       # a review artifact must not sink a render
            print(f"WARNING: production package could not be written: {exc}")
        # Refresh scorecard & reproducibility manifest with post-render QA + final MP4 digest.
        try:
            from core.production_package import write_package_scorecard, write_reproducibility_manifest
            write_package_scorecard(bd)
            write_reproducibility_manifest(bd, script, edit_rhythm.SHORT, extra_artifacts=[out.name])
        except Exception as exc:
            print(f"Post-render scorecard/repro manifest refresh skipped: {exc}")
        checkpoint.mark("quality", "done")
        update_video(job_id, video_path=str(out), status="done", error=None)
        from core.recovery import archive_recovered_failure
        archive_recovered_failure(bd, job_id)
        return out
    except BaseException as exc:
        try:
            update_video(job_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:1000])
        except Exception:
            pass
        try:
            from core.recovery import write_failure_report
            write_failure_report(job_id, exc, build_dir=bd, pipeline="shorts")
        except Exception:
            pass
        raise


_GRAPHIC_TYPES = {"context_graphic", "chapter_title", "chart", "timeline", "document", "evidence",
                  "diagram", "map", "infographic", "callout", "scientific_animation", "ai_reconstruction"}


def _shot_picture(shot) -> str:
    """How one documentary shot may be cut: still, clip, page, presenter or graphic.

    Text-bearing pictures (cards, charts, slates, source pages are pages, maps)
    are never cropped: a punch-in would cut their edges off. Presenter shots
    only widen and punch in. Everything else is reframed inside its one file.
    """
    kind = str(shot.get("visual_type") or "").strip().lower()
    if kind == "chapter_title" or kind in _GRAPHIC_TYPES or shot.get("chart_spec") or shot.get("timeline_events"):
        return "graphic"
    if shot.get("presenter_mode") or kind in {"presenter", "interview"}:
        return "presenter"
    if kind == "source_evidence_screenshot":
        return "page"
    media = shot.get("_media") or {}
    # A rendered graphic clip carries its provenance beside the file.
    if media.get("project_graphic") or shot.get("asset_provenance", {}).get("asset_type") in {
            "programmatic_graphic", "editorial_context_graphic", "source_webpage_screenshot"}:
        return "page" if kind == "source_evidence_screenshot" else "graphic"
    return "still" if media.get("type") == "image" else "clip"


def _plan_longform_edit(script, shot_timeline, timings, total):
    """Cuts, parallax and sound cues for a documentary, from its measured narration.

    Runs after picture repair (so a replacement card is already a card) and
    before the cinema plan. Rights repair runs later; when it substitutes a
    card it drops the shot's edit list (see ``replace_rights_picture``).
    """
    from core.sound_effects import cues_for, spaced
    kind = edit_rhythm.DOCUMENTARY
    texts = edit_rhythm.unit_texts(script, kind)
    words = " ".join(texts).split()
    if not words or not shot_timeline:
        return {"changes": [], "sfx": []}
    clock = edit_rhythm.WordClock.measured(timings, total).fit(len(words))
    silences = edit_rhythm.pause_windows(clock, edit_rhythm.authored_pauses(script, kind))
    candidates = edit_rhythm.cut_candidates(words, clock)
    limits = edit_rhythm.hold_limits(kind)
    from core.studio_feedback import pacing, direct
    weak = pacing("documentary")
    changes, wanted, parallax_chapters = [], [], set()
    for index, shot in enumerate(shot_timeline):
        start = float(shot.get("_start") or 0.0)
        duration = float(shot.get("_dur") or 0.0)
        if duration <= 0 or not (shot.get("_media") or {}).get("path"):
            continue
        picture = _shot_picture(shot)
        edit = edit_rhythm.segment_edit(start, start + duration, index, picture, limits, candidates, silences)
        chapter = shot.get("_chapter_index")
        # The framework asks for a depth move once per chapter, on a still.
        if picture == "still" and duration >= 4.0 and chapter not in parallax_chapters:
            edit = edit_rhythm.with_parallax(edit, duration)
            parallax_chapters.add(chapter)
        edit = direct(edit, picture, str(shot.get("narration") or ""), index, start, duration, total, weak)
        if edit:
            settings = dict(shot.get("cinema_settings") or {})
            settings["edit"] = edit
            shot["cinema_settings"] = settings
            changes.extend(round(start + float(row["offset"]), 3) for row in edit[1:])
        # Sound: what the beat asked for, else what its kind of picture calls for.
        if (shot.get("beat_part") or 1) > 1:
            # A different B-roll source cannot inherit the original target box.
            shot.pop("tracking", None)
            shot.pop("transition", None)
            continue
        asked = cues_for(shot.get("sfx") or shot.get("sound_design"), start, shot.get("_beat_seconds", duration))
        vtype = str(shot.get("visual_type") or "").strip().lower()
        if asked:
            wanted.extend(asked)
        elif vtype == "map":
            wanted.append((start, "tick"))
        elif vtype in {"document", "evidence", "source_evidence_screenshot"}:
            wanted.append((start, "paper"))
        elif vtype in {"chart", "timeline"}:
            wanted.append((start, "tick"))
        elif vtype == "archival":
            wanted.append((start, "shutter"))
    # A riser leads into each breathing moment: it starts as the reveal lands
    # and the narration stops, then the silence itself is the beat.
    wanted.extend((low, "riser") for low, _high in silences)
    first_in_chapter = {}
    for shot in shot_timeline:
        chapter = shot.get("_chapter_index")
        if chapter is not None and chapter not in first_in_chapter and shot.get("_media"):
            first_in_chapter[chapter] = float(shot.get("_start") or 0.0)
    wanted.extend((start, "impact") for start in first_in_chapter.values() if start > 0.5)
    kept = spaced(wanted)
    from bisect import bisect_right
    active = {}
    for shot in shot_timeline:
        shot["sfx"] = []
        if (shot.get("_media") or {}).get("path") and float(shot.get("_dur") or 0) > 0:
            active.setdefault(round(float(shot.get("_start") or 0), 3), shot)
    starts = sorted(active)
    for time, name in kept:
        index = bisect_right(starts, time) - 1
        if index >= 0:
            owner = active[starts[index]]
            if time < starts[index] + float(owner["_dur"]) + .001:
                owner["sfx"].append({"at": time, "sound": name})
    return {"changes": sorted(set(changes)), "sfx": kept}


def build_longform(script: dict, job_id: int, build_dir: Path = None, language: str = "hindi", voice_gender: str = "male",
                   subtitle_language: str | None = None) -> Path:
    """Build a 16:9 long-form video from a section-based script.

    ``subtitle_language`` (or ``SUBTITLE_LANGUAGE``): english (default), hindi,
    hinglish, or ``source`` for captions exactly as spoken. Stages are
    checkpointed; re-running the same job reuses narration, subtitle
    translation, acquired visuals and rendered segments.
    """
    from core.editor_longform import FADE as documentary_fade, render as lf_render
    import subprocess
    bd = build_dir or (cfg.BUILD_DIR / f"job_{job_id}")
    bd.mkdir(parents=True, exist_ok=True)
    import json
    # Migrate only exact, known legacy URLs from official publishers/academic
    # sources before release metadata and screenshot capture are generated.
    from core.source_evidence import normalize_known_source_urls
    migrated_sources = normalize_known_source_urls(script)
    if migrated_sources:
        print(f"Updated {migrated_sources} legacy source URL record(s) to current publisher pages.")
    # Persist the exact generated storyboard so later review/mapping passes can
    # rerender the same timeline instead of regenerating narration with Gemini.
    (bd / "script.json").write_text(
        json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    release_metadata = {
        "title": str(script.get("title") or script.get("video_title") or "").strip(),
        "description": str(script.get("description") or "").strip(),
        "tags": script.get("tags") or [],
        "sources": script.get("sources") or [],
        "claims": script.get("claims") or [],
    }
    (bd / "release_metadata.json").write_text(
        json.dumps(release_metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    sections = script.get("sections", [])
    if not sections:
        raise ValueError("Long-form script must contain at least one section.")
    if any(not str(sec.get("narration", "")).strip() for sec in sections):
        raise ValueError("Every long-form section must contain non-empty narration.")
    from core.research_verification import write_research_verification_report
    research_report = write_research_verification_report(
        script, script.get("research_sources", []), bd
    )
    print(
        f"Research verification dossier: {research_report['source_count']} sources, "
        f"{research_report['claim_count']} claims; human fact-check required."
    )
    # Retrieve the cited source text and check claim-to-passage traceability before
    # expensive narration/visual work. This is a relevance check, not a truth verdict.
    from core.documentary_research_engine import audit_documentary_sources
    source_text_audit = audit_documentary_sources(script, bd)
    print(
        "Source-text audit: "
        f"{source_text_audit['retrieved_source_count']}/{source_text_audit['source_count']} sources retrieved; "
        f"{source_text_audit['source_text_supported_claim_count']}/{source_text_audit['claim_count']} claims "
        "have a matching passage."
    )
    if source_text_audit["status"] != "PASS":
        raise RuntimeError(
            "Documentary research preflight failed before narration. "
            "At least one cited source could not be retrieved or one material claim "
            "could not be matched to its cited source text. Inspect "
            f"{bd / 'research_source_text_audit.json'} and correct the research ledger."
        )
    # Validate new structured storyboards before generating any media.
    if any(any(isinstance(item, dict) for item in (sec.get("visuals") or [])) for sec in sections):
        from core.script_engine import validate_longform_storyboard
        validate_longform_storyboard(script)

    # Validate every cited source-page screenshot BEFORE Chatterbox synthesis
    # and footage acquisition. A dead URL must not waste a 1–2 hour build.
    source_evidence_capture_records = []
    source_evidence_required_beat_failures = []
    source_evidence_cache = {}
    if os.getenv("SOURCE_EVIDENCE_REQUIRE_SCREENSHOT", "1").strip().lower() in {"1", "true", "yes"}:
        from core.source_evidence import preflight_source_evidence
        evidence_beats = []
        for section in sections:
            for beat in _visual_beats_for_section(section, script.get("category", "general")):
                kind = str(beat.get("visual_type") or "").strip().lower()
                if kind in {"chart", "timeline", "document", "evidence"} or beat.get("chart_spec") or beat.get("timeline_events"):
                    evidence_beats.append(beat)
        (source_evidence_cache, source_evidence_capture_records,
         source_evidence_required_beat_failures) = preflight_source_evidence(
            script, evidence_beats, bd / "source_evidence_screenshots"
        )
        if source_evidence_required_beat_failures:
            failed_refs = sorted({
                ref for failure in source_evidence_required_beat_failures
                for ref in (failure.get("source_refs") or [])
            })
            # Name the URL and capture reason: job logs and artifacts are not
            # readable from every environment, so the failure message itself
            # must identify the dead or uncapturable page (dispatch16 could
            # only see "Failed source IDs: ['S6']").
            from core.source_evidence import format_failed_sources
            raise RuntimeError(
                "Source-evidence preflight failed before narration or visual production. "
                "Repair the cited source URLs or storyboard references and rerun. "
                "Failed sources: "
                + format_failed_sources(script, source_evidence_capture_records,
                                        failed_refs)
            )
    cat = script.get("category","")
    disclaimer = cat in ("finance","markets","money")

    # Build full narration
    full_narration = " ".join(sec.get("narration","") for sec in sections)
    checkpoint = Checkpoint(job_id, bd, content_type="documentary")
    update_video(job_id, status="building", error=None)
    from core.production_speech import format_settings
    with format_settings("longform_documentary", language):
        voice_path, timings = _voice_stage(checkpoint, full_narration, bd, language, voice_gender,
                                           refuse_robotic=True,
                                           breaks=edit_rhythm.voice_breaks(script, edit_rhythm.DOCUMENTARY))
    # Enforce the documentary-only neural voice contract before any footage,
    # animation or expensive visual rendering begins. Shorts/news keep their
    # existing provider policy and do not enter this gate.
    voice_binding = _bind_voice_inputs(bd, voice_path, full_narration, language, timings,
                                       "documentary", script)
    from core.documentary_audio_engine import write_narration_contract
    audio_contract = write_narration_contract(bd, timings, full_narration, language)
    print(f"Documentary narration contract: {audio_contract['status']} "
          f"({audio_contract['provider']}; {audio_contract['phrase_count']} phrases).")
    total = _media_seconds(voice_path)
    # The script gate counts words; this one measures the narration that was actually
    # synthesised, before any visual is fetched or rendered.
    runtime_report = measured_runtime_report(script, full_narration, total)
    import json as _json
    (bd / "runtime_report.json").write_text(_json.dumps(runtime_report, indent=2), encoding="utf-8")
    print(f"Measured narration: {runtime_report['narration_minutes']:.1f} min, "
          f"{runtime_report['words']} words, {runtime_report['words_per_minute']:.0f} words a minute.")
    if runtime_report["status"] == "FAIL":
        raise RuntimeError(runtime_report["issue"])
    # Packaging runs only after a finished video exists (see write_final_package below).
    package_timings, package_total = timings, total

    # Chapter boundaries follow the measured narration (phrase timings from the
    # voice stage) instead of a word-count estimate, so chapter slates, lower
    # thirds and visuals change exactly when each chapter is spoken.
    from core.timing import align_units
    used_ids = set()
    # One footage report per documentary: which providers answered, what was
    # rejected and why, and which scenes still need a person.
    from core import footage_report, footage_sources
    footage_sources.reset_run_state()
    footage_sources.set_run_subject(script.get("title"), script.get("topic"), script.get("category"))
    # The finished film is refused when a source is smaller than the visual audit's floor, so
    # refuse such a clip here, while the next candidate can still take its place.
    from core import visual_consistency
    os.environ.setdefault("FOOTAGE_MIN_WIDTH", str(visual_consistency.MIN_SOURCE_WIDTH))
    os.environ.setdefault("FOOTAGE_MIN_HEIGHT", str(visual_consistency.MIN_SOURCE_HEIGHT))
    footage_run = footage_report.begin_run(f"long-form job {job_id}")
    from core import speech_cues
    speech_words = speech_cues.measure(bd, voice_path, language, total)
    section_spans = align_units([str(sec.get("narration", "")) for sec in sections], timings, total,
                                min_duration=3.0)
    for sec, (span_start, span_end) in zip(sections, section_spans):
        sec["_start"] = span_start
        sec["_dur"] = span_end - span_start
    fallback_state = {"cards": [], "reused": 0}

    # Documentary subtitles are translated independently from the narration voice.
    # The spoken audio and its timing remain untouched; only visible subtitle text
    # changes. This runs BEFORE visuals so a translation outage fails fast instead
    # of after every asset has been produced, and its result is checkpointed.
    from core.subtitle_translation import (
        documentary_subtitle_language, english_subtitle_report, translate_longform_subtitles,
    )
    # Leave the implicit target to the channel policy. Explicit translations take priority.
    subtitle_target = documentary_subtitle_language(
        subtitle_language or os.getenv("SUBTITLE_LANGUAGE"))
    translation_path = bd / "subtitle_translation.json"

    def _translate():
        try:
            lines, titles = translate_longform_subtitles(
                timings, sections, target_language=subtitle_target, source_language=language)
            mode = subtitle_target
        except Exception as exc:
            if os.getenv("SUBTITLE_TRANSLATION_FALLBACK", "fail").strip().lower() != "source":
                raise
            print(f"WARNING: subtitle translation failed ({exc}); showing captions as spoken "
                  "because SUBTITLE_TRANSLATION_FALLBACK=source.")
            lines, titles = list(timings), [str(sec.get("title") or "") for sec in sections]
            mode = "source_fallback"
        english_check = None
        if subtitle_target == "english":
            # Whatever produced the text (translation, or the narration as spoken), it is
            # only burned in and exported if it really is English.
            english_check = english_subtitle_report([text for _, _, text in lines] + list(titles))
            if english_check["status"] != "PASS":
                raise RuntimeError(
                    "Subtitles are not English and were not rendered: " + " ".join(english_check["issues"])
                    + (" The translation failed and the spoken text is not English." if mode == "source_fallback" else "")
                )
        translation_path.write_text(json.dumps(
            {"target": subtitle_target, "mode": mode, "english_check": english_check,
             "captions": [[float(a), float(b), str(c)] for a, b, c in lines], "titles": titles},
            ensure_ascii=False, indent=2), encoding="utf-8")
        return {"target": subtitle_target, "mode": mode}

    checkpoint.run("subtitles", _translate, files=[translation_path.name],
                   input_hash=stable_hash(subtitle_target, language, timings,
                                          [sec.get("title") for sec in sections]))
    _translated = json.loads(translation_path.read_text(encoding="utf-8"))
    from core.subtitles_export import clamp_to_narration
    raw_captions = [(float(a), float(b), str(c)) for a, b, c in _translated["captions"]]
    subtitle_timings = clamp_to_narration(raw_captions, total)
    clamped = sum(1 for raw, fixed in zip(raw_captions, subtitle_timings) if fixed[1] < raw[1])
    if clamped:
        print(f"WARNING: {clamped} caption cue end(s) reached past the narration and were "
              f"clamped to its end.")
    subtitle_titles = list(_translated["titles"])

    # Build a multi-shot visual timeline from each section's visual beat list.
    # Optional SadTalker chapter intros use the exact narration audio segment.
    shot_timeline = []
    missing_visuals = []
    # Source evidence was preflighted before narration; keep its cache and report.
    presenter_mode = os.getenv("PRESENTER_MODE", "still_cpu").strip().lower()
    presenter_enabled = os.getenv("PRESENTER_ENABLED", "0").strip().lower() in {"1", "true", "yes"}
    presenter_image = os.getenv("PRESENTER_IMAGE", "assets/presenter/presenter_master.png")
    from core.presenter import require_grant
    auto_avatar = presenter_mode == "talking_avatar_auto"
    avatar_directory = None
    if presenter_enabled and auto_avatar:
        from core.avatar_clip_generation import generate_chapter_avatar_clips
        avatar_directory = generate_chapter_avatar_clips(voice_path, sections, voice_gender, bd)
        if not isinstance(avatar_directory, Path) or not avatar_directory.is_dir():
            raise RuntimeError("Missing automatic presenter render directory")
        presenter_mode = "talking_avatar"
    # Resolve ONE project-wide Visual Style Bible so every chapter slate, map,
    # chart, timeline, and context card shares a coherent visual identity.
    from core.visual_style_bible import resolve_style_bible
    _pd = script.get("project_details") if isinstance(script.get("project_details"), dict) else {}
    style_bible = resolve_style_bible(
        topic=str(script.get("title") or script.get("topic") or ""),
        category=str(script.get("category") or "general"),
        pipeline="documentary",
        brand_colors=_pd.get("brand_colors"),
        style_override=script.get("visual_style") or os.getenv("DOCUMENTARY_VISUAL_STYLE") or None,
    )
    (bd / "visual_style_bible.json").write_text(
        json.dumps(style_bible, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"  visual style bible: {style_bible['theme_id']} ({style_bible['label']})")

    for i, sec in enumerate(sections):
        narration = str(sec.get("narration", ""))
        beats = _visual_beats_for_section(sec, script.get('category', 'general'))
        durations = _visual_beat_durations(narration, beats, sec["_dur"])
        shot_cursor = sec["_start"]
        if presenter_enabled and presenter_mode == "still_cpu":
            from core.presenter_scene import render_presenter_scene
            presenter_duration = min(5.0, max(2.5, sec["_dur"] * 0.16))
            grant = require_grant(Path(presenter_image).expanduser(), presenter_mode)
            presenter_clip = render_presenter_scene(
                i + 1, presenter_duration, bd, image_path=presenter_image
            )
            if not presenter_clip:
                raise RuntimeError("Requested still presenter produced no clip")
            actual_duration = float(subprocess.check_output(
                [ffprobe_bin(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(presenter_clip)]
            , timeout=PROBE_TIMEOUT).strip())
            from core.presenter_quality import write_presenter_metadata
            write_presenter_metadata(presenter_clip, {
                "provider": "AI Studio CPU still presenter", "presenter_mode": "still_cpu",
                "portrait_asset": Path(presenter_image).name,
                "licence_status": "ALLOW", "rights": grant,
                "lip_sync_verified": False,
                "notice": "This mode animates a still portrait; it is not lip-sync.",
            })
            presenter_shot = dict(sec)
            presenter_shot["_chapter_index"] = i
            presenter_shot["title"] = sec.get("title", "")
            presenter_shot["presenter_mode"] = "still_cpu"
            presenter_shot["presenter_sync_status"] = "not_lipsynced"
            presenter_shot["presenter_lip_sync_verified"] = False
            presenter_shot["_start"] = shot_cursor
            presenter_shot["_dur"] = actual_duration
            presenter_shot["_media"] = {"type": "video", "path": str(presenter_clip)}
            shot_timeline.append(presenter_shot)
            shot_cursor += actual_duration
            remaining = max(sec["_dur"] - actual_duration, 0.0)
            scale = remaining / max(sum(durations), 0.001)
            durations = [value * scale for value in durations]
        elif presenter_enabled and presenter_mode == "talking_avatar":
            # Use one pre-rendered browser avatar clip per chapter. The editor
            # mutes source-video audio and keeps the continuous narration track.
            from core.talking_avatar import find_section_clip, probe_duration
            avatar_clip = find_section_clip(i + 1, directory=avatar_directory)
            if avatar_clip is None:
                raise FileNotFoundError(
                    f"Talking Avatar clip missing for chapter {i + 1}. "
                    "Create it in avatar_studio from this chapter's narration audio, "
                    f"then save it as assets/presenter_clips/presenter_section_{i + 1:02d}.mp4 "
                    "(or .webm). Set PRESENTER_MODE=talking_avatar."
                )
            if not auto_avatar:
                grant = require_grant(Path(avatar_clip), "talking_avatar")
            actual_duration = probe_duration(avatar_clip)
            if actual_duration <= 0 or actual_duration > sec["_dur"] + 0.75:
                raise ValueError(
                    f"Talking Avatar clip for chapter {i + 1} is {actual_duration:.2f}s, "
                    f"but the chapter narration is {sec['_dur']:.2f}s. Recreate the clip "
                    "from that chapter's exact narration audio so lip-sync stays aligned."
                )
            from core.presenter_quality import (
                analyse_presenter_motion, inspect_presenter_clip, read_presenter_metadata,
                read_render_record, write_presenter_metadata,
            )
            # The narration slice the clip was rendered from, when it is on record. Comparing
            # the clip with its own length proves nothing.
            recorded = read_presenter_metadata(avatar_clip)
            render_record = read_render_record(avatar_clip)
            if auto_avatar:
                model = render_record.get("avatar")
                if model not in ("Microsoft Rocketbox business female 04 (MIT)",
                                  "Microsoft Rocketbox business male 01 (MIT)"):
                    raise ValueError("Unknown built-in avatar. Check the renderer and model licence.")
                with Path(avatar_clip).open("rb") as stream:
                    from hashlib import file_digest
                    grant = dict(source=model, licence="MIT", credit="Microsoft Rocketbox",
                                 decision="ALLOW", sha256=file_digest(stream, "sha256").hexdigest())
            expected_duration = recorded.get("narration_segment_seconds")
            validation = inspect_presenter_clip(
                avatar_clip, expected_duration=expected_duration,
                tolerance_seconds=0.75 if expected_duration is None else 0.25, require_audio=True,
                ffprobe=ffprobe_bin(),
            )
            if validation["status"] == "FAIL":
                raise ValueError(
                    f"Talking Avatar clip for chapter {i + 1} failed A/V validation: "
                    + "; ".join(validation["issues"])
                )
            # Count the frames that are really different and check the mouth moves with the
            # voice. A file that states 30 fps but repeats one picture is not accepted.
            motion = analyse_presenter_motion(
                avatar_clip, mouth_box=render_record.get("mouth_box"),
                mouth_track=render_record.get("mouth_open_per_frame"),
                ffmpeg=ffmpeg_bin(), ffprobe=ffprobe_bin(),
            )
            if motion["status"] == "FAIL":
                raise ValueError(
                    f"Talking Avatar clip for chapter {i + 1} failed the motion check: "
                    + "; ".join(motion["issues"])
                )
            write_presenter_metadata(avatar_clip, {
                "provider": "AI Studio Avatar Studio (Talking Avatar SDK)" if auto_avatar else grant["source"],
                "asset_type": "ai_generated_video", "ai_generated": True,
                "model": "AI Studio Avatar Studio 3D renderer" if auto_avatar else "external",
                "prompt": "3D virtual documentary presenter generated from the chapter narration audio; an illustrative host, not a real interview or documentary source." if auto_avatar else recorded.get("prompt", ""),
                "presenter_mode": "talking_avatar",
                "validation": validation, "motion": motion, "lip_sync_verified": False,
                "human_visual_review": "pending",
                "licence": grant["licence"], "rights": grant,
                "licence_status": "ALLOW",
                "notice": "AI-generated presenter footage. Frame, freeze and mouth-movement measurements do not prove phoneme-level lip-sync; a person must watch the clip before release.",
            })
            presenter_shot = dict(sec)
            presenter_shot["visual_type"] = "presenter"
            presenter_shot["subject"] = "3D virtual documentary presenter"
            presenter_shot["visual_prompt"] = (
                "3D virtual documentary presenter speaking directly to camera for the chapter introduction: "
                + str(sec.get("title") or "chapter introduction")
            )
            presenter_shot["_chapter_index"] = i
            presenter_shot["title"] = sec.get("title", "")
            presenter_shot["presenter_mode"] = "talking_avatar"
            measured = motion["status"] == "PASS" and validation["status"] == "PASS"
            presenter_shot["presenter_sync_status"] = (
                "motion_measured_human_review_pending" if measured else "duration_aligned_review"
            )
            presenter_shot["presenter_motion"] = {
                key: motion.get(key) for key in (
                    "status", "distinct_frame_rate", "longest_frozen_seconds", "repeated_frame_ratio",
                    "voiced_mouth_motion_ratio", "mouth_track_offset_frames", "mouth_measured", "warnings",
                )
            }
            presenter_shot["presenter_human_review"] = "pending"
            presenter_shot["presenter_lip_sync_verified"] = False
            presenter_shot["_start"] = shot_cursor
            presenter_shot["_dur"] = actual_duration
            presenter_shot["_media"] = {"type": "video", "path": str(avatar_clip)}
            shot_timeline.append(presenter_shot)
            shot_cursor += actual_duration
            remaining = max(sec["_dur"] - actual_duration, 0.0)
            scale = remaining / max(sum(durations), 0.001)
            durations = [value * scale for value in durations]
        elif presenter_enabled and presenter_mode == "sadtalker":
            presenter_duration = min(6.0, max(2.0, sec["_dur"] * 0.22))
            from core.presenter import generate_section_presenter
            grant = require_grant(Path(presenter_image).expanduser(), presenter_mode)
            repo = Path(os.getenv("SADTALKER_DIR", "")).expanduser()
            models = [require_grant(repo / "checkpoints" / name, presenter_mode)
                      for name in ("SadTalker_V0.0.2_256.safetensors", "mapping_00229-model.pth.tar")]
            presenter_clip = generate_section_presenter(
                voice_path, sec["_start"], presenter_duration, i + 1, bd
            )
            if not presenter_clip:
                raise RuntimeError("Requested SadTalker presenter produced no clip")
            actual_duration = float(subprocess.check_output(
                [ffprobe_bin(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(presenter_clip)]
            , timeout=PROBE_TIMEOUT).strip())
            from core.presenter_quality import write_presenter_metadata
            from core.presenter_quality import read_presenter_metadata
            validation = read_presenter_metadata(presenter_clip).get("validation") or {}
            if validation.get("status") != "PASS":
                raise ValueError("Missing passing SadTalker validation")
            write_presenter_metadata(presenter_clip, {
                "rights": grant, "model_rights": models, "licence_status": "ALLOW"
            })
            sync_status = "duration_aligned"
            presenter_shot = dict(sec)
            presenter_shot["_chapter_index"] = i
            presenter_shot["title"] = sec.get("title", "")
            presenter_shot["presenter_mode"] = "sadtalker"
            presenter_shot["presenter_sync_status"] = sync_status
            presenter_shot["presenter_lip_sync_verified"] = False
            presenter_shot["_start"] = shot_cursor
            presenter_shot["_dur"] = actual_duration
            presenter_shot["_media"] = {"type": "video", "path": str(presenter_clip)}
            shot_timeline.append(presenter_shot)
            shot_cursor += actual_duration
            remaining = max(sec["_dur"] - actual_duration, 0.0)
            scale = remaining / max(sum(durations), 0.001)
            durations = [value * scale for value in durations]
        elif presenter_enabled and presenter_mode not in {"still_cpu", "off", "none"}:
            raise ValueError(f"Unsupported PRESENTER_MODE: {presenter_mode}. Use talking_avatar_auto, talking_avatar, still_cpu, sadtalker, or off.")
        # A short animated chapter slate establishes clear documentary structure.
        # Root cause of drifting long-form visuals: the slate budget used the whole
        # chapter length and ignored the presenter intro already placed, so every
        # chapter overran by the intro's length and each later chapter's pictures
        # arrived that much further behind the narration.
        title_duration, slate_durations = _slate_budget(sec["_dur"], shot_cursor - sec["_start"], durations)
        if title_duration >= 1.5:
            from core.documentary_editorial_qa import clamp_display_text
            slate_title = clamp_display_text(sec.get("title") or f"Chapter {i + 1}")
            try:
                from core.graphic_scenes import render_chapter_title
                title_clip = render_chapter_title(slate_title,
                                                  i + 1, title_duration, bd / "chapter_slates",
                                                  period=str(sec.get("time_period") or sec.get("period") or ""),
                                                  style=style_bible)
            except Exception as exc:
                print(f"WARNING: chapter title slate skipped: {exc}")
                title_clip = None
            if title_clip:
                title_text = slate_title
                title_shot = dict(sec)
                title_shot.update({
                    "_chapter_index": i,
                    "visual_type": "chapter_title",
                    "subject": "Animated documentary chapter title slate",
                    "visual_prompt": (
                        "A short animated documentary chapter title slate displaying the chapter heading: "
                        + title_text + ". This is an intentional editorial title card, not B-roll."
                    ),
                    "narration": "Chapter title: " + title_text,
                    "on_screen_text": title_text,
                    "_start": shot_cursor, "_dur": title_duration,
                    "_media": {"type": "video", "path": str(title_clip)},
                })
                shot_timeline.append(title_shot)
                shot_cursor += title_duration
                durations = slate_durations
        # Evidence screenshots need a readable on-screen interval. Rebalance
        # within this chapter instead of silently skipping a cited source when
        # its anchor happened to receive a very short beat allocation.
        from core.source_evidence import allocate_evidence_beat_durations
        durations = speech_cues.beat_lengths(sec, beats, speech_words, shot_cursor) or durations
        durations = allocate_evidence_beat_durations(beats, durations)
        for j, (beat, shot_dur) in enumerate(zip(beats, durations)):
            shot = dict(sec)
            shot["title"] = sec.get("title", "") if j == 0 else ""
            shot["_start"] = shot_cursor
            shot["_chapter_index"] = i
            shot["_dur"] = shot_dur
            shot_cursor += shot_dur
            prompt = ("Create a documentary shot illustrating ONLY this spoken narration moment. "
                      "Depict the same subject, action, process and setting; never substitute generic filler. "
                      "Photorealistic premium 16:9 B-roll, clear focal subject, realistic lighting, "
                      "no text, labels, watermarks or logos. Narration anchor: " + beat.get("anchor", "") +
                      ". Visual direction: " + beat["prompt"])
            shot.update({
                "narration": beat.get("anchor") or narration,
                "visual_prompt": prompt,
                "visual_type": beat.get("visual_type", "stock"),
                "subject": beat.get("subject", ""),
                "location": beat.get("location", ""),
                "time_period": beat.get("time_period", ""),
                "shot_size": beat.get("shot_size", ""),
                "camera_movement": beat.get("camera_movement", ""),
                "visual_guardrail": beat.get("visual_guardrail", ""),
                "source_refs": beat.get("source_refs", []),
                "chart_spec": beat.get("chart_spec"),
                "timeline_events": beat.get("timeline_events", []),
                "on_screen_text": _clamp_beat_text(beat.get("on_screen_text", "")),
                "sound_design": beat.get("sound_design", ""),
                "sfx": beat.get("sfx", ""),
                **{k: beat[k] for k in ("transition", "tracking", "role", "narration_passage", "diagram_type", "lunar_view", "phase_range", "comparison_spec", "kpi_spec", "lower_third_spec") if k in beat},
                "map_spec": beat.get("map_spec"),
            })
            # For data, timeline and document beats, briefly show a genuine
            # screenshot of the exact cited source page at the matching narration moment.
            # The screenshot is never generated or substituted with a fake article image.
            evidence_kind = str(beat.get("visual_type") or "").strip().lower()
            if evidence_kind in {"chart", "timeline", "document", "evidence"} or beat.get("chart_spec") or beat.get("timeline_events"):
                try:
                    from core.source_evidence import cited_source_records, capture_source_screenshot
                    cited = cited_source_records(beat, research_source_records(script))
                    explicit_refs = list(beat.get("source_refs") or [])
                    explicit_refs.extend((beat.get("chart_spec") or {}).get("source_refs") or [])
                    for event in beat.get("timeline_events") or []:
                        explicit_refs.extend(event.get("source_refs") or [])
                    beat_screenshot_captured = False
                    if explicit_refs and not cited:
                        failure = {
                            "status": "FAILED",
                            "reason": "No valid HTTP(S) research source matched the evidence beat's source_refs.",
                            "source_refs": list(dict.fromkeys(str(ref) for ref in explicit_refs)),
                        }
                        source_evidence_capture_records.append(failure)
                        source_evidence_required_beat_failures.append(failure)
                    for source in cited:
                        source_id = source["source_id"]
                        if source_id not in source_evidence_cache:
                            captured = capture_source_screenshot(
                                source, bd / "source_evidence_screenshots"
                            )
                            source_evidence_cache[source_id] = captured
                            source_evidence_capture_records.append(captured)
                        captured = source_evidence_cache[source_id]
                        if captured.get("status") != "CAPTURED":
                            continue
                        evidence_duration = min(4.0, float(shot_dur) * 0.30)
                        if evidence_duration < 1.25 or float(shot_dur) - evidence_duration < 1.0:
                            continue
                        evidence_shot = dict(shot)
                        evidence_shot.update({
                            "_start": float(shot["_start"]),
                            "_dur": evidence_duration,
                            "visual_type": "source_evidence_screenshot",
                            "subject": source.get("publisher") or "Original source",
                            "visual_prompt": "Real webpage screenshot from the cited original source; show the actual article/report page, not a generated imitation.",
                            "visual_disclosure": "Original source webpage screenshot captured during documentary production; capture time and source URL are recorded in the source sidecar.",
                            "source_screenshot": captured,
                            "source_refs": [source_id],
                            "asset_provenance": {
                                "asset_type": "source_webpage_screenshot",
                                "ai_generated": False,
                                "source_id": source_id,
                                "publisher": source.get("publisher"),
                                "source_url": source.get("url"),
                                "capture_metadata": captured.get("metadata_path"),
                            },
                            "_media": {"type": "image", "path": captured["path"]},
                        })
                        shot["_start"] = float(shot["_start"]) + evidence_duration
                        shot["_dur"] = float(shot["_dur"]) - evidence_duration
                        shot_timeline.append(evidence_shot)
                        beat_screenshot_captured = True
                        print(
                            f"  long-form source evidence {i+1}.{j+1}: real webpage screenshot "
                            f"from {source.get('publisher')} ({source_id})"
                        )
                        break
                    if cited and not beat_screenshot_captured:
                        failure = {
                            "status": "FAILED",
                            "reason": "No cited source webpage could be captured for this evidence beat.",
                            "source_refs": [row["source_id"] for row in cited],
                            "chapter": i + 1,
                            "beat": j + 1,
                        }
                        source_evidence_required_beat_failures.append(failure)
                        print(f"WARNING: no real source screenshot captured for evidence beat {i+1}.{j+1}.")
                except Exception as exc:
                    # Evidence-beat exceptions must remain visible to the strict
                    # screenshot gate; logging alone could silently let a cited
                    # chart/document beat through without its source-page capture.
                    failure = {
                        "status": "FAILED",
                        "reason": f"{type(exc).__name__}: {exc}",
                        "source_refs": list(dict.fromkeys(str(ref) for ref in locals().get("explicit_refs", []) if str(ref).strip())),
                        "chapter": i + 1,
                        "beat": j + 1,
                    }
                    source_evidence_capture_records.append(failure)
                    source_evidence_required_beat_failures.append(failure)
                    print(f"WARNING: source webpage screenshot unavailable for beat {i+1}.{j+1}: {type(exc).__name__}: {exc}")

            # Use Manim/Blender for supported educational animation beats before
            # requesting footage. These clips are labelled conceptual illustrations.
            from core.animation_integration import render_animation
            animation = render_animation(
                narration=beat.get("anchor") or narration,
                visual_type=beat.get("visual_type", ""),
                visual_prompt=beat.get("prompt", ""),
                output_dir=bd, scene_id=f"documentary_{i + 1}_{j + 1}",
                duration_seconds=shot["_dur"] + documentary_fade,
                content_type="documentary",
            )
            if animation:
                shot["_media"] = {"type": "video", "path": str(animation["path"])}
                shot["visual_type"] = "scientific_animation"
                shot["asset_provenance"] = {
                    "asset_type": "scientific_animation",
                    "provider": animation["provider"],
                    "automated_qa": animation["automated_qa"],
                    "renderer": animation["renderer"],
                    "source": str(animation["path"].with_suffix(animation["path"].suffix + ".source.json")),
                }
                shot_timeline.append(shot)
                print(f"  long-form visual {i+1}.{j+1}: {animation['renderer']} conceptual animation (automated QA PASS)")
                continue

            # Render structured data/evidence beats locally before requesting B-roll.
            # The renderer consumes only supplied values; unsupported specs fall through.
            graphic_path = None
            try:
                graphic_path = _documentary_graphic(checkpoint, shot, shot_dur, bd,
                                                    f"graphic_{i}_{j}", style_bible)
            except Exception as exc:
                print(f"WARNING: graphic scene {i+1}.{j+1} failed; trying B-roll: {exc}")
            if graphic_path:
                shot["_media"] = {"type": "video", "path": str(graphic_path)}
                shot_timeline.append(shot)
                print(f"  long-form visual {i+1}.{j+1}: animated {beat.get('visual_type')} graphic")
                continue
            kws = beat["keywords"] or sec.get("keywords", ["documentary"])
            # Search with concise semantic anchors, not cinematic camera/lens prose.
            scene_search_brief = _scene_search_brief(beat, kws)
            shot["_picture_repair"] = {"keywords": list(kws), "brief": scene_search_brief, "chapter": i, "beat": j,
                                       "kicker": str(sec.get("title") or f"Chapter {i+1}")[:40],
                                       "card_keywords": beat.get("keywords") or None,
                                       "card_allowed": str(beat.get("visual_type") or "").lower() != "archival"}
            # Resume: a visual acquired for this exact prompt by an interrupted
            # attempt is reused instead of being searched/generated again.
            shot_limit = max_shot_seconds()
            visual_policy = {name: os.getenv(name, "") for name in
                             ("LONGFORM_VISUAL_MODE", "FREE_ONLY_MODE", "AI_VIDEO_MODE", "AI_VIDEO_ENABLED",
                              "AI_VIDEO_PROVIDER", "OPENVINO_LTX_MODEL_DIR")}
            prompt_signature = stable_hash("documentary-visual-v3", prompt, beat, kws, shot_dur, shot_limit,
                                           script.get("category"), visual_policy)
            visual_stage = f"visual_{i}_{j}"
            previous = (checkpoint.get(visual_stage) or {})
            previous_result = previous.get("result") or {}
            if os.getenv("AI_STUDIO_RESUME", "1").strip().lower() not in {"0", "false", "no", "off"}:
                restored = _resume_documentary_beat(checkpoint, visual_stage, prompt_signature, shot, previous_result)
                if restored is not None:
                    fallback_state["reused"] += 1
                    shot_timeline.extend(restored)
                    continue
            attempt_dir = _new_visual_attempt_dir(bd, f"chapter-{i + 1:03d}-beat-{j + 1:03d}-")
            img_p = attempt_dir / f"limg{i}_{j}.jpg"
            clip_p = attempt_dir / f"lraw{i}_{j}.mp4"
            visual_mode = os.getenv("LONGFORM_VISUAL_MODE", "video_first").strip().lower()
            if visual_mode not in {"video_first", "image_first"}:
                raise ValueError("LONGFORM_VISUAL_MODE must be video_first or image_first.")
            # Long-form documentaries should use moving B-roll by default.
            # Images remain a fallback when no relevant stock clip is found.
            if visual_mode == "video_first":
                ai_video_mode = os.getenv("AI_VIDEO_MODE", "fallback").strip().lower()
                if ai_video_mode == "prefer" and generate_ai_video(prompt, clip_p, aspect_ratio="16:9", budget_dir=bd):
                    shot["_media"] = {"type": "video", "path": str(clip_p)}
                    print(f"  long-form visual {i+1}.{j+1}: AI-generated video (preferred mode)")
                elif fetch_clip(kws, clip_p, used_ids, scene_prompt=scene_search_brief):
                    shot["_media"] = {"type": "video", "path": str(clip_p)}
                    print(f"  long-form visual {i+1}.{j+1}: stock video")
                elif ai_video_mode != "prefer" and generate_ai_video(prompt, clip_p, aspect_ratio="16:9", budget_dir=bd):
                    shot["_media"] = {"type": "video", "path": str(clip_p)}
                    print(f"  long-form visual {i+1}.{j+1}: AI-generated video")
                elif _generate_scene_image(prompt, img_p, category=script.get("category", "general"),
                                             search_query=scene_search_brief):
                    shot["_media"] = {"type": "image", "path": str(img_p)}
                    print(f"  long-form visual {i+1}.{j+1}: generated image fallback")
                else:
                    if str(beat.get("visual_type") or "").lower() == "archival":
                        from core.graphic_scenes import render_context_graphic
                        context_path = render_context_graphic(shot, shot_dur, attempt_dir, f"archival_context_{i}_{j}",
                                                              style=style_bible)
                        if context_path:
                            shot["_media"] = {"type": "image", "path": str(context_path)}
                            shot["visual_type"] = "context_graphic"
                            shot["archival_source_unavailable"] = True
                            shot["visual_disclosure"] = "Context graphic — not archival footage; no authentic archival asset was available."
                            shot["asset_provenance"] = {
                                "asset_type": "editorial_context_graphic",
                                "archival_authenticity_status": "not_archival",
                                "disclosure_required": True,
                            }
                            print(f"  long-form visual {i+1}.{j+1}: disclosed context graphic (not archival)")
                        else:
                            raise RuntimeError(
                                f"Archival source unavailable and context graphic failed for chapter {i+1}, beat {j+1}."
                            )
                    else:
                        card_p = attempt_dir / f"lcard{i}_{j}.jpg"
                        if _fallback_card(card_p, beat.get("anchor") or narration, size=(W_L, H_L),
                                          kicker=str(sec.get("title") or f"Chapter {i+1}")[:40],
                                          index=i, total=len(sections),
                                          category=script.get("category", "general"),
                                          keywords=beat.get("keywords") or None):
                            shot["_media"] = {"type": "image", "path": str(card_p)}
                            shot["visual_type"] = "context_graphic"
                            shot["visual_disclosure"] = "Original explainer graphic; no scene-matched footage or image was available."
                            fallback_state["cards"].append(str(card_p))
                            print(f"  long-form visual {i+1}.{j+1}: disclosed explainer card (no provider responded)")
                        else:
                            raise RuntimeError(
                                f"No scene-matched video or image was available for long-form chapter {i+1}, beat {j+1}. "
                                "Configure a visual provider; refusing unrelated filler."
                            )
            else:
                if _generate_scene_image(prompt, img_p, category=script.get("category", "general"),
                                          search_query=scene_search_brief):
                    shot["_media"] = {"type": "image", "path": str(img_p)}
                elif fetch_clip(kws, clip_p, used_ids, scene_prompt=scene_search_brief):
                    shot["_media"] = {"type": "video", "path": str(clip_p)}
                else:
                    card_p = attempt_dir / f"lcard{i}_{j}.jpg"
                    if str(beat.get("visual_type") or "").lower() != "archival" and _fallback_card(
                            card_p, beat.get("anchor") or narration, size=(W_L, H_L),
                            kicker=str(sec.get("title") or f"Chapter {i+1}")[:40], index=i,
                            total=len(sections), category=script.get("category", "general"),
                            keywords=beat.get("keywords") or None):
                        shot["_media"] = {"type": "image", "path": str(card_p)}
                        shot["visual_type"] = "context_graphic"
                        shot["visual_disclosure"] = "Original explainer graphic; no scene-matched footage or image was available."
                        fallback_state["cards"].append(str(card_p))
                    else:
                        raise RuntimeError(
                            f"No scene-matched visual was available for long-form chapter {i+1}, beat {j+1}. "
                            "Image generation and relevant stock search both failed; refusing unrelated footage."
                        )
            # A beat longer than the shot limit gets further, different pictures for the same
            # narration. Explainer cards and context graphics are not multiplied.
            is_substitute = (str(shot["_media"]["path"]) in fallback_state["cards"]
                             or shot.get("visual_type") == "context_graphic")

            def more_pictures(number, _i=i, _j=j, _kws=kws, _brief=scene_search_brief, _prompt=prompt):
                extra_clip = attempt_dir / f"lraw{_i}_{_j}_{number}.mp4"
                if fetch_clip(_kws, extra_clip, used_ids, scene_prompt=_brief):
                    return {"type": "video", "path": str(extra_clip)}
                extra_image = attempt_dir / f"limg{_i}_{_j}_{number}.jpg"
                angle = ("a different angle and framing of the same subject",
                         "a close-up detail of the same subject",
                         "a wide establishing view of the same setting")[(number - 2) % 3]
                if _generate_scene_image(_prompt + f" Show {angle}.", extra_image,
                                         category=script.get("category", "general"), search_query=_brief):
                    return {"type": "image", "path": str(extra_image)}
                return None

            base_start = float(shot["_start"])
            beat_shots = [shot] if is_substitute else split_long_beat(shot, more_pictures, shot_limit)
            if len(beat_shots) > 1:
                print(f"  long-form visual {i+1}.{j+1}: {shot_dur:.0f} s beat covered by {len(beat_shots)} pictures")
            parts, output_files = [], []
            for item in beat_shots:
                media = dict(item["_media"])
                media["path"] = str(media["path"])
                parts.append({"media": media, "offset": float(item["_start"]) - base_start,
                              "duration": float(item["_dur"]), "beat_part": item.get("beat_part"),
                              "beat_parts": item.get("beat_parts")})
                output_files.extend(_checkpoint_visual_files(media["path"], bd))
            checkpoint.mark(visual_stage, "done", input_hash=prompt_signature,
                            result={"parts": parts, "fallback_card": is_substitute}, files=output_files)
            shot_timeline.extend(beat_shots)

    source_evidence_report = {
        "capture_count": sum(1 for row in source_evidence_capture_records if row.get("status") == "CAPTURED"),
        "failure_count": sum(1 for row in source_evidence_capture_records if row.get("status") != "CAPTURED"),
        "captures": source_evidence_capture_records,
        "required_beat_failures": source_evidence_required_beat_failures,
        "notice": "Screenshots show the original source webpage as captured at build time. They are visual source context, not independent verification of the claims.",
    }
    (bd / "source_evidence_capture_report.json").write_text(
        json.dumps(source_evidence_report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"Source webpage screenshots: {source_evidence_report['capture_count']} captured, "
        f"{source_evidence_report['failure_count']} unavailable."
    )
    if (os.getenv("SOURCE_EVIDENCE_REQUIRE_SCREENSHOT", "0").strip().lower() in {"1", "true", "yes"}
            and source_evidence_required_beat_failures):
        failures = [
            f"{row.get('source_id') or row.get('source_refs') or 'source'}: {row.get('reason') or 'capture failed'}"
            for row in source_evidence_required_beat_failures
        ]
        raise RuntimeError(
            "Required real source-page screenshot evidence is unavailable for one or more data/document beats. "
            "Refusing a documentary that displays sourced claims without their original source-page screenshot: "
            + "; ".join(failures[:6])
        )

    # Optional second-pass Wan2.1 handoff: mapped review shots replace the
    # corresponding generated visuals before the EDL, review manifest and render.
    wan_review_path = os.getenv("WAN_MAPPED_REVIEW_REPORT", "").strip()
    if wan_review_path:
        from core.wan_timeline_adapter import apply_mapped_wan_review
        wan_result = apply_mapped_wan_review(shot_timeline, wan_review_path)
        print(
            f"Wan2.1 timeline adapter: {wan_result['applied_count']} clips applied; "
            "all mapped clips remain pending human review and rights clearance."
        )

    # Measure every chosen B-roll picture with the final audit's rule and replace the ones it
    # would refuse, while replacing is still possible.
    def replace_picture(shot, problem, attempt):
        plan = shot["_picture_repair"]
        stem = f"{plan['chapter']}_{plan['beat']}_{int(shot.get('beat_part') or 1)}_{attempt}"
        if attempt < 3:
            clip = bd / f"lfix{stem}.mp4"
            brief = replacement_search_brief(plan, problem)
            if fetch_clip(plan["keywords"], clip, used_ids, scene_prompt=brief):
                return {"type": "video", "path": str(clip)}
            return None
        card = bd / f"lcardfix{stem}.jpg"
        # The disclosed card is the last resort for EVERY beat, archival
        # included: an honest "footage found was unusable" graphic beats
        # refusing the whole film when no clip exists (the disclosure already
        # tells the viewer what happened). _fallback_card may still return
        # None, so a genuinely unrenderable shot keeps failing closed.
        if _fallback_card(
                card, shot.get("narration") or "", size=(W_L, H_L), kicker=plan["kicker"], index=plan["chapter"],
                total=len(sections), category=script.get("category", "general"), keywords=plan["card_keywords"]):
            shot["visual_type"] = "context_graphic"
            shot["visual_disclosure"] = "Original explainer graphic; the footage found for this moment was unusable."
            fallback_state["cards"].append(str(card))
            return {"type": "image", "path": str(card), "project_graphic": True}
        return None

    picture_repairs = repair_unusable_pictures(shot_timeline, replace_picture)
    (bd / "picture_repair_report.json").write_text(json.dumps({
        "checked_rule": "core.visual_consistency.picture_defects on the seconds each shot shows",
        "replaced": sum(1 for item in picture_repairs if item["resolved"]),
        "unresolved": sum(1 for item in picture_repairs if not item["resolved"]),
        "shots": picture_repairs,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    for item in picture_repairs:
        print(f"  picture check: shot {item['shot']} ({item['problem']}) "
              + ("replaced" if item["resolved"] else "could NOT be replaced"))
        record_repair(bd, stage="pictures", defect=str(item["problem"]),
                      root_cause=str(item["problem"]),
                      strategy="replace_broll_picture",
                      outcome="repaired" if item["resolved"] else "escalated",
                      shot=item["shot"], attempts=item["attempts"],
                      original=item["original"],
                      replacement=item.get("replacement"))
    unresolved_pictures = [item for item in picture_repairs if not item["resolved"]]
    if unresolved_pictures:
        raise RuntimeError(
            f"No usable footage for {len(unresolved_pictures)} shot(s): the picture found is unusable and no "
            "replacement exists (" + "; ".join(
                f"shot {item['shot']}: {item.get('remaining_problem') or item['problem']}"
                for item in unresolved_pictures[:6]) + "). Refusing to render a film that the picture audit would reject.")

    if not any(item.get("_media", {}).get("path") for item in shot_timeline):
        raise RuntimeError("No usable long-form visuals were generated. Configure an image provider or add licensed clips.")
    if fallback_state["reused"]:
        print(f"Resume: reused {fallback_state['reused']} visuals acquired by an earlier attempt.")
    from core import explainer_cards
    fallback_report = explainer_cards.write_fallback_report(
        bd, [item.get("_media", {}).get("path") for item in shot_timeline
             if item.get("_media", {}).get("path") and not item.get("presenter_mode")
             and item.get("visual_type") != "chapter_title"],
        explainer_cards.max_share(0.10))

    # Cuts inside each shot, one depth move per chapter and the sound cues,
    # planned on the measured narration. This must precede the cinema plan,
    # which carries the unknown "edit" setting through unchanged.
    edit_plan = _plan_longform_edit(script, shot_timeline, timings, total)
    (bd / "edit_plan.json").write_text(json.dumps(edit_plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Edit plan: {len(edit_plan['changes'])} reframing cuts, {len(edit_plan['sfx'])} sound cues.")

    # Add a reviewable per-shot cinema plan and pass camera controls into FFmpeg rendering.
    shot_timeline[:] = plan_cinematic_shots(shot_timeline, defaults={"aspect_ratio": "16:9"})
    write_cinematic_shot_plan(shot_timeline, bd / "cinematic_shot_plan.json", defaults={"aspect_ratio": "16:9"})

    # A presenter is only a brief on-camera introduction. Reject renders where
    # presenter clips consume the chapter and leave no room for documentary B-roll.
    visual_coverage = validate_documentary_visual_coverage(shot_timeline, total)
    # Each chapter's shots must add up to that chapter's narration; otherwise the
    # pictures slide against the voice for the rest of the film.
    drift = _timeline_drift(shot_timeline, sections)
    visual_coverage["max_chapter_drift_seconds"] = round(drift, 3)
    if drift > 0.25:
        print(f"WARNING: visual timeline differs from narration by up to {drift:.2f}s in a chapter.")
    (bd / "visual_coverage_report.json").write_text(
        json.dumps(visual_coverage, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        "Documentary visual coverage: "
        f"{visual_coverage['non_presenter_ratio']:.1%} non-presenter visuals, "
        f"{visual_coverage['presenter_ratio']:.1%} presenter."
    )

    # Produce a deterministic editorial EDL before final rendering so every
    # shot, music cue, overlay and missing visual is reviewable alongside the MP4.
    try:
        from core.documentary_edl import build_edit_decision_list
        tone = str(script.get("tone") or script.get("category") or "investigative")
        requested_runtime = script.get("runtime_minutes") or script.get("target_runtime_minutes")
        edl = build_edit_decision_list(
            shot_timeline, sections, total, tone=tone,
            target_platform="YouTube 16:9",
            requested_runtime_minutes=float(requested_runtime) if requested_runtime else None,
        )
        edl_path = bd / "edit_decision_list.json"
        edl_path.write_text(json.dumps(edl, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            f"Documentary EDL: {len(edl['timeline'])} timeline events, "
            f"{len(edl['music'])} chapter music cues, "
            f"{len(edl['missing_asset_requests'])} missing-asset/review requests."
        )
        for warning in edl["qa_report"]["fixes_applied"]:
            print(f"EDL QA: {warning}")
    except Exception as exc:
        print(f"ERROR: documentary EDL generation failed: {exc}")
        raise RuntimeError("Documentary edit-decision list is required for editorial review.") from exc

    # Save a reviewable shot manifest and sample frames before final rendering.
    try:
        import json
        # Every overlay field the editorial visual QA reads (on_screen_text
        # OR title) is clamped here, after all producers have written and
        # before the dossier records the shots (run31: shot_0019 shipped a
        # 49-character title the per-site clamps never touched).
        clamp_shot_display_text(shot_timeline)
        # Rights repair runs BEFORE the visual dossier is built: replacements
        # change media paths, and the render verifies every path against this
        # dossier (_verify_documentary_visuals), so the dossier must record the
        # post-repair timeline. (run30: shot4 was replaced for rights after the
        # dossier was written and the render correctly refused the mismatch.)
        from core.asset_licensing import build_licence_register
        licence_report = build_licence_register(shot_timeline, bd)

        def replace_rights_picture(shot, problem, attempt):
            plan = shot.get("_picture_repair") or {}
            chapter, beat = int(plan.get("chapter") or 0), int(plan.get("beat") or 0)
            if attempt < 2 and plan.get("keywords"):
                clip = bd / f"rightslfix_{chapter}_{beat}_{attempt}.mp4"
                brief = replacement_search_brief(plan, problem)
                if fetch_clip(plan["keywords"], clip, used_ids, scene_prompt=brief):
                    return {"type": "video", "path": str(clip)}
                return None
            # Unique per shot (see rights_card_path) and never empty: a
            # plan-less shot has no kicker and may have no narration, and a
            # card that cannot render would leave the row blocked forever.
            card = rights_card_path(bd, shot, plan, attempt)
            text = (shot.get("narration") or shot.get("title")
                    or shot.get("on_screen_text")
                    or "No footage with verified rights was available for this moment.")
            if _fallback_card(
                    card, text, size=(W_L, H_L),
                    kicker=plan.get("kicker") or str(script.get("title") or "Visual note")[:40],
                    index=chapter, total=len(sections),
                    category=script.get("category", "general"),
                    keywords=plan.get("card_keywords")):
                shot["visual_type"] = "context_graphic"
                # A text card is shown whole: the planned reframing would crop it.
                settings = dict(shot.get("cinema_settings") or {})
                settings.pop("edit", None)
                shot["cinema_settings"] = settings
                shot.pop("tracking", None)
                shot["sfx"] = []
                shot["visual_disclosure"] = (
                    "Original explainer graphic; no footage with verified rights "
                    "was available for this moment.")
                fallback_state["cards"].append(str(card))
                return {"type": "image", "path": str(card), "project_graphic": True}
            return None

        rights_records, rebuilt_report, rights_remaining = repair_blocked_rights(
            shot_timeline, bd, replace_rights_picture)
        if rebuilt_report is not None:
            licence_report = rebuilt_report
        for item in rights_records:
            print(f"  rights check: shot {item['shot_id']} ({item['problem']}) "
                  + ("replaced" if item["resolved"] else "could NOT be replaced"))
            record_repair(bd, stage="rights", defect=str(item["problem"]),
                          root_cause=str(item["problem"]),
                          strategy="replace_rights_asset_or_disclosed_card",
                          outcome="repaired" if item["resolved"] else "escalated",
                          shot=item["shot_id"], attempts=item["attempt"],
                          original=None, replacement=item.get("replacement"))
        if rights_remaining:
            raise RuntimeError(
                "Rights-blocked shots remain after replacement and disclosed fallback: "
                + ", ".join(rights_remaining[:8])
                + ". Refusing to render a film the rights QA would reject.")

        from core.visual_production import build_visual_review
        from core.visual_consistency import audit_visual_consistency
        visual_report = build_visual_review(
            shot_timeline, bd,
            research_sources=script.get("sources") or script.get("research_sources", [])
        )
        consistency_report = audit_visual_consistency(visual_report, bd)
        visual_report["licence_register"] = licence_report
        # A resumed build reuses acquired visuals and searches nothing; keep the
        # report written by the run that did the searching.
        if footage_run.scenes or not (bd / footage_report.REPORT_JSON).is_file():
            footage_summary = footage_run.write(bd)["summary"]
            visual_report["footage_provider_report"] = dict(footage_summary, file=footage_report.REPORT_JSON)
            print(
                f"Footage providers: {footage_summary['scenes_with_footage']} of "
                f"{footage_summary['scenes_searched']} searched scenes received validated footage from "
                f"{len(footage_summary['providers_with_validated_download'])} provider(s); "
                f"{footage_summary['scenes_needing_manual_review']} need manual review. "
                f"See {footage_report.REPORT_MARKDOWN}."
            )
        (bd / "visual_review_report.json").write_text(
            json.dumps(visual_report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"Asset rights register: {licence_report['asset_count']} assets; "
            f"{licence_report['eligible_pending_human_review']} eligible pending human review; "
            f"{licence_report['blocked_count']} blocked."
        )
        for item in licence_report["blocked_assets"]:
            print(f"ASSET RIGHTS BLOCKED: {item['shot_id']}: {item['reason']}")
        # Append verified asset credits to the YouTube description metadata.
        release_path = bd / "release_metadata.json"
        if release_path.is_file():
            release_data = json.loads(release_path.read_text(encoding="utf-8"))
            description = str(release_data.get("description") or "").strip()
            credits_text = Path(licence_report["credits_path"]).read_text(encoding="utf-8").strip()
            from core.review_contract import fit_description
            release_data["description"] = fit_description(
                (description + "\n\n" + credits_text).strip())
            release_data["asset_licence_register"] = "licenses.csv"
            release_path.write_text(json.dumps(release_data, ensure_ascii=False, indent=2), encoding="utf-8")
        quality_by_id = {row["shot_id"]: row for row in consistency_report.get("shots", [])}
        for shot in visual_report.get("shots", []):
            shot["visual_quality"] = quality_by_id.get(shot.get("shot_id"), {"status": "unavailable"})
        visual_report["visual_consistency_summary"] = consistency_report.get("summary", {})
        (bd / "visual_review_report.json").write_text(
            json.dumps(visual_report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"Visual review: {visual_report['shot_count']} shots; human approval required.")
        print(f"Visual consistency: {consistency_report['status']} ({consistency_report['summary']['measured_shot_count']} measured shots).")
        for issue in consistency_report.get("issues", []):
            print(f"VISUAL QUALITY {issue['level'].upper()}: {issue['message']}")
        for issue in visual_report.get("issues", []):
            print(f"VISUAL REVIEW {issue['level'].upper()}: {issue['message']}")
    except Exception as exc:
        print(f"ERROR: visual review report could not be generated: {exc}")
        # Keep the cause in the message: annotations, the job row and the
        # rejection diagnostics all read str(exc) of THIS error, and run32
        # failed with nothing but the wrapper text to go on.
        raise RuntimeError(
            "Documentary visual-review and licensing evidence are required; refusing an "
            f"unreviewable render: {type(exc).__name__}: {exc}") from exc

    timings = subtitle_timings
    subtitle_sections = [dict(sec, subtitle_title=subtitle_titles[i]) for i, sec in enumerate(sections)]
    ass = bd / "subs.ass"
    slate_windows = [(float(shot.get("_start", 0.0)), float(shot.get("_start", 0.0)) + float(shot.get("_dur", 0.0)))
                     for shot in shot_timeline if shot.get("visual_type") == "chapter_title"]
    _make_ass_longform(timings, subtitle_sections, total, ass, disclaimer, quiet_windows=slate_windows)
    speech_cues.refine(ass, speech_words, _ts)
    try:
        from core.subtitles_export import write_sidecars
        from core.fonts import contains_devanagari
        caption_language = "hi" if any(contains_devanagari(text) for _, _, text in timings) else "en"
        write_sidecars(timings, bd, "captions", caption_language)
    except Exception as exc:
        if os.getenv("STUDIO_PRODUCTION_NARRATION"):
            raise
        print(f"WARNING: SRT/VTT caption sidecars could not be written: {exc}")

    music = _pick_music()
    cfg.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = cfg.OUTPUT_DIR / f"longform_{job_id}.mp4"
    credits_file = bd / "credits.txt"
    # The review package reads licenses.csv with package_blocks_use; verify
    # that exact rule after every mutation and before the expensive render, so
    # a rights problem fails the build here — with the row's own notes —
    # instead of hours later at packaging (run31).
    from core.asset_licensing import package_blocks_use
    blocked_rows = [row for row in _read_licence_rows(bd / "licenses.csv")
                    if package_blocks_use(row)]
    if blocked_rows:
        detail = "; ".join(
            f"{row.get('shot_id')}: status {row.get('use_status')!r}"
            + (", fallback required"
               if str(row.get("fallback_required") or "").strip().lower() in {"true", "1", "yes"} else "")
            + (f" — {str(row.get('notes') or '')[:160]}" if row.get("notes") else "")
            for row in blocked_rows[:8])
        raise RuntimeError(
            "The review package would reject the licence register; refusing to "
            "render a film the rights QA would reject: " + detail)
    # The finishing audit rejects uncovered sentences. Report them before
    # encoding a long film, while retaining the EDL for targeted repairs.
    uncovered = edl["qa_report"].get("unmatched_narration_sentences")
    if uncovered:
        raise RuntimeError(
            f"Documentary EDL: {len(uncovered)} sentences lack visual anchors. "
            "Check edit_decision_list.json and supply the exact narration_passage "
            "on each multi-sentence visual before rendering."
        )
    checkpoint.mark("render", "running")
    # Persistent segments are content-checked; the final output is replaced
    # only after its visual inputs, dossier and rights records remain unchanged.
    render_identity_path = _render_verified_documentary(
        shot_timeline, visual_report, bd, voice_path, ass, total, out, music, lf_render,
        voice_binding)
    render_inputs = (bd / "visual_review_report.json", ass, bd / "licenses.csv", credits_file)
    checkpoint.mark("render", "done", files=[str(path.resolve()) for path in
                                              (out, *render_inputs, render_identity_path)])
    _quality_check(job_id, out, ass, bd, documentary=True,
                   body_seconds=total if credits_file.is_file() else None)
    if os.getenv("STUDIO_REVIEW_MODELS"):
        from core.local_evidence import inspect as review_models
        review_models(out, bd, ((shot["_start"], shot["_dur"],
                                 shot.get("narration") or shot.get("visual_prompt") or shot.get("title") or "")
                                for shot in shot_timeline))
    # Stage 5 binds the actual encoded file to its narration master, EDL and English captions.
    from core.documentary_finishing import audit_finished_documentary
    finishing_report = audit_finished_documentary(out, bd, total, ffprobe=ffprobe_bin())
    if finishing_report["status"] != "PASS":
        raise RuntimeError(
            "Documentary edit/finishing audit failed: "
            + "; ".join(finishing_report.get("issues", [])[:8])
        )
    print(
        "Documentary finishing audit: "
        f"{finishing_report['metrics'].get('width')}x{finishing_report['metrics'].get('height')} "
        f"at {finishing_report['metrics'].get('fps')} fps; "
        f"{finishing_report['metrics'].get('english_subtitle_cue_count', 0)} English subtitle cues."
    )
    gated = _apply_fallback_gate(bd / "quality_report.json", fallback_report)
    if gated:
        update_video(job_id, quality_score=gated["score"], quality_status=gated["status"])
    # Package only a finished, probed video; the audit then sees the real final MP4.
    try:
        from core.production_package import write_final_package
        write_final_package(bd, script, edit_rhythm.DOCUMENTARY, out,
                            timings=package_timings, total=package_total)
    except Exception as exc:                           # a review artifact must not sink a render
        print(f"WARNING: production package could not be written: {exc}")
    # Refresh scorecard & reproducibility manifest with post-render QA, EDL, and final MP4 digest.
    try:
        from core.production_package import write_package_scorecard, write_reproducibility_manifest
        write_package_scorecard(bd)
        write_reproducibility_manifest(bd, script, edit_rhythm.DOCUMENTARY, extra_artifacts=[out.name])
    except Exception as exc:
        print(f"Post-render scorecard/repro manifest refresh skipped: {exc}")
    checkpoint.mark("quality", "done")
    # Create topic-based thumbnail options automatically; no MP4 download is needed.
    try:
        from core.thumbnail import generate_topic_variants
        thumb_dir = bd / "thumbnails"
        thumbs = generate_topic_variants(script.get("title", "New video"), script, thumb_dir,
                                         channel=cfg.CHANNEL_NAME)
        update_video(job_id, thumb_path=str(thumbs[0]))
    except Exception as exc:
        print(f"Thumbnail generation skipped: {exc}")
    update_video(job_id, video_path=str(out), status="done", error=None)
    from core.recovery import archive_recovered_failure
    archive_recovered_failure(bd, job_id)
    return out


def _record_failures(function):
    """Persist the failure reason on the job row so the dashboard/CLI can show it."""
    import functools

    @functools.wraps(function)
    def wrapper(script, job_id, *args, **kwargs):
        try:
            return function(script, job_id, *args, **kwargs)
        except BaseException as exc:
            try:
                update_video(job_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:1000])
            except Exception:
                pass
            try:
                from core.recovery import write_failure_report
                build_dir = kwargs.get("build_dir")
                if build_dir is None and len(args) >= 1:
                    build_dir = args[0]
                pipeline = "longform" if "longform" in str(getattr(function, "__name__", "")) else "shorts"
                write_failure_report(job_id, exc, build_dir=build_dir, pipeline=pipeline)
            except Exception:
                pass
            raise
    return wrapper


build_longform = _record_failures(build_longform)

# Record one event per complete render operation.
from core.monitoring import monitored as _monitored
from core.ffmpeg_utils import PROBE_TIMEOUT, ffmpeg_bin, ffprobe_bin
build_shorts = _monitored("pipeline", "build_shorts", build_shorts)
build_longform = _monitored("pipeline", "build_longform", build_longform)
