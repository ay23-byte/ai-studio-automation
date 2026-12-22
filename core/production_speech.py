"""Prepare independent speech QA for production Chatterbox builds.

All scheduled paths invoke the same voice stage. A calibration clip is
temporary, outside the delivery directory and never substitutes for speech.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile
from threading import RLock

PROFILE = "verified-v1"
_LOCK = RLock()


def enabled():
    setting = os.getenv("STUDIO_PRODUCTION_NARRATION", "").strip()
    if setting and setting != PROFILE:
        raise ValueError("Unknown production narration profile")
    return bool(setting)


def _qualified_engine(language):
    """Live-verified (PN-015/PN-016) engine and voices per language.

    English uses Chatterbox. Hindi/Hinglish use the contrast-qualified
    Edge voices: blanket-Chatterbox Indic builds failed strict phrase QA
    on every phrase (CI-002; runs 51036571971 and 51082201267), while the
    qualified Edge configurations passed the full acceptance evidence
    chain. Returns (engine, allowed_voices_or_None).
    """
    if language == "english":
        return "chatterbox", None
    if language == "hinglish":
        return "edge", {"hi-IN-MadhurNeural"}
    return "edge", {"hi-IN-MadhurNeural", "hi-IN-SwaraNeural"}


def _sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@contextmanager
def _settings(**settings):
    saved = {key: os.environ.get(key) for key in settings}
    try:
        os.environ.update({key: str(value) for key, value in settings.items()})
        yield
    finally:
        for key, previous in saved.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


def _models(language, root):
    from huggingface_hub import snapshot_download
    from tools.narration_model_cache import retry_hub
    from tools.narration_duration_acceptance import provision_matrix_asr

    def download(*args, **kwargs):
        return retry_hub(lambda: snapshot_download(*args, **kwargs))

    decoder = provision_matrix_asr(language, root, download)
    speaker = download("speechbrain/spkrec-ecapa-voxceleb")
    if not Path(decoder).is_dir() or not Path(speaker).is_dir():
        raise ValueError("Missing speech verification model")
    return decoder, speaker


def _anchor(language, gender, root, synth, probe, expected_engine="chatterbox",
            voices=None):
    from tools.narration_duration_acceptance import (
        ANCHOR, _SHORT_REFERENCE, _REFERENCE_EXTENSION, REFERENCE_MIN_WPM, REFERENCE_MAX_WPM,
    )
    # Never copy a private recording into a job folder or change its identity.
    # A private reference clip conditions Chatterbox only; Edge identity must
    # be anchored by audio synthesized with the qualified Edge voice itself.
    if expected_engine == "chatterbox":
        from core.voice import _chatterbox_reference_audio
        private = _chatterbox_reference_audio()
        if private is not None:
            duration = probe(private)["duration_seconds"]
            if not 6 <= duration <= 30:
                raise ValueError("Private speaker QA requires a 6–30 second reference")
            return private.resolve()
        if os.getenv("CHATTERBOX_REFERENCE_AUDIO_PATH", "").strip():
            raise ValueError("Configured voice reference is unavailable")
    short = _SHORT_REFERENCE[language]
    for index, text in enumerate((ANCHOR[language], short, ANCHOR[language]+" "+_REFERENCE_EXTENSION[language])):
        folder = root / f"calibration-{index}"
        audio, _ = synth(text, folder, language=language, gender=gender)
        report = json.loads((folder/"narration_synthesis_report.json").read_text(encoding="utf-8"))
        if (report.get("actual_engine") != expected_engine or report.get("fallback_reason")
                or report.get("language") != language or report.get("audio_sha256") != _sha(audio)
                or (voices is not None and report.get("voice") not in voices)
                or report.get("text_sha256") != hashlib.sha256(text.encode()).hexdigest()):
            raise ValueError("Speaker calibration identity mismatch")
        seconds = probe(audio)["duration_seconds"]
        if 6 <= seconds <= 30 and REFERENCE_MIN_WPM <= 60*len(text.split())/seconds <= REFERENCE_MAX_WPM:
            return Path(audio).resolve()
    raise ValueError("No usable calibration anchor")


@contextmanager
def _fresh_speaker():
    # Chatterbox caches the most recent conditioning tensors in the model.
    # Never let the next default-speaker job inherit a private reference.
    from core import voice
    voice._CHATTERBOX_MODEL = None
    try:
        yield
    finally:
        voice._CHATTERBOX_MODEL = None


@contextmanager
def production_session(language, gender, synth):
    """Set up one strict production call, restoring settings even on error."""
    if not enabled():
        yield
        return
    from core.ffmpeg_utils import probe_streams
    if language not in {"english", "hindi", "hinglish"}:
        raise ValueError("Unsupported production language")
    expected_engine, voices = _qualified_engine(language)
    if any(os.getenv(k, "").strip().lower() != expected_engine
           for k in ("TTS_ENGINE", "TTS_REQUIRE_ENGINE")):
        raise ValueError(
            f"Production {language} builds require the qualified {expected_engine} engine")
    if voices is not None:
        configured_voice = os.getenv("TTS_VOICE", "").strip()
        if configured_voice and configured_voice not in voices:
            raise ValueError(f"Production {language} builds require a qualified Edge voice")
    indic = language in {"hindi", "hinglish"}
    if indic and not Path(os.getenv("STUDIO_QWEN_ASR_PYTHON", "")).is_file():
        raise RuntimeError("Install the isolated Qwen interpreter before narration")
    # Mirror the acceptance-matrix pinning (tools/narration_duration_acceptance):
    # the qualified Edge voice, its pronunciation policy and the reference
    # voice identity are fixed for the whole session, repairs included.
    edge_policy = {}
    if expected_engine == "edge":
        edge_policy["STUDIO_HINDI_TTS_PRONUNCIATION_POLICY"] = "nasal-mark"
        if language == "hinglish":
            from src.narration_hindi_pronunciation import HINGLISH_POLICY
            edge_policy["STUDIO_HINGLISH_EDGE_POLICY"] = HINGLISH_POLICY
    with _LOCK, _fresh_speaker(), tempfile.TemporaryDirectory(prefix="studio-speaker-") as directory:
        root = Path(directory)
        decoder, speaker = _models(language, root)
        # Calibration cannot itself require a pre-existing speaker reference.
        with _settings(STUDIO_STRICT_NARRATION_QA="0", CHATTERBOX_CACHE_DIR=str(root/"cache"),
                       TTS_PRONUNCIATION_MAP="{}", TTS_PROSODY_PROFILE="contextual",
                       **edge_policy):
            reference = _anchor(language, gender, root, synth, probe_streams,
                                expected_engine, voices)
        fingerprint = _sha(reference)
        reference_voice = (os.getenv("TTS_VOICE", "").strip() or "hi-IN-MadhurNeural") \
            if expected_engine == "edge" else ""
        with _settings(STUDIO_STRICT_NARRATION_QA="1", STUDIO_SPEAKER_REFERENCE=reference,
                       STUDIO_SPEAKER_REFERENCE_SHA256=fingerprint, STUDIO_LOCAL_SPEAKER_MODEL=speaker,
                       STUDIO_LOCAL_QWEN_ASR_MODEL=decoder if indic else "",
                       STUDIO_LOCAL_WHISPER_MODEL="" if indic else decoder,
                       STUDIO_HINDI_ASR_ENGINE="qwen3" if language == "hindi" else "",
                       STUDIO_HINGLISH_ASR_ENGINE="qwen3" if language == "hinglish" else "",
                       STUDIO_SPEAKER_REFERENCE_VOICE=reference_voice,
                       CHATTERBOX_REFERENCE_AUDIO_PATH=reference,
                       CHATTERBOX_REFERENCE_REQUIRED="1" if expected_engine == "chatterbox" else "0",
                       TTS_PROSODY_PROFILE="contextual", **edge_policy):
            yield
            if _sha(reference) != fingerprint:
                raise ValueError("Speaker reference changed during synthesis")


def verify_report(report, language, reference):
    """Enforce the same checks on new and resumed audio."""
    if not enabled():
        return
    from src.narration_qwen_asr import QWEN_ID
    gate = report.get("strict_narration_qa") or {}
    indic = language in {"hindi", "hinglish"}
    expected = "local_qwen3_asr" if indic else "local_faster_whisper"
    expected_engine, voices = _qualified_engine(language)
    expected_mode = ("reference_conditioned" if expected_engine == "chatterbox"
                     else "provider_voice")
    if (language not in {"english", "hindi", "hinglish"} or not isinstance(gate, dict)
            or report.get("actual_engine") != expected_engine
            or report.get("requested_engine") != expected_engine
            or report.get("fallback_reason") is not None or report.get("language") != language
            or gate.get("engine") != expected_engine or gate.get("status") != "TECHNICAL_PASS"
            or gate.get("repair_status") != "PASS" or gate.get("speaker_status") != "MATCH"
            or gate.get("mastering_status") != "TECHNICAL_PASS"
            or gate.get("unresolved_phrase_indices") != [] or gate.get("uninspected_phrase_count") != 0
            or gate.get("lexical_asr_engine") != expected
            or (indic and gate.get("lexical_asr_model") != QWEN_ID)
            or (voices is not None and report.get("voice") not in voices)
            or not report.get("audio_sha256") or gate.get("audio_sha256") != report["audio_sha256"]
            or report.get("production_narration_profile") != PROFILE
            or report.get("voice_identity_mode") != expected_mode
            or not report.get("speaker_reference_sha256")
            or (reference != "default-speaker" and report["speaker_reference_sha256"] != reference)):
        raise ValueError("Production narration lacks matching lexical, speaker or mastering evidence")


def record_session(path, report, language, reference):
    """Add production-only provenance after verifying the raw synthesis result."""
    if not enabled():
        return
    fingerprint = os.environ["STUDIO_SPEAKER_REFERENCE_SHA256"]
    if _sha(os.environ["CHATTERBOX_REFERENCE_AUDIO_PATH"]) != fingerprint:
        raise ValueError("Configured speaker changed during synthesis")
    expected_engine, _voices = _qualified_engine(language)
    if expected_engine == "chatterbox":
        report.update(production_narration_profile=PROFILE, speaker_reference_sha256=fingerprint,
                      voice_identity_mode="reference_conditioned",
                      voice="Chatterbox multilingual reference speaker",
                      configured_voice="Chatterbox multilingual reference speaker")
    else:
        # Fixed provider voice: keep the synthesis report's actual voice
        # identity; verify_report enforces it is the qualified Edge voice.
        report.update(production_narration_profile=PROFILE, speaker_reference_sha256=fingerprint,
                      voice_identity_mode="provider_voice")
    verify_report(report, language, reference)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
    try:
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
                             encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def synthesise_checked(synth, text, directory, *, language, gender, **options):
    """Try one stronger text-conditioning setting after exhausted short Indic repair."""
    try:
        return synth(text, directory, language=language, gender=gender, **options)
    except ValueError as exc:
        # Never retry speaker/mastering errors, infrastructure failures or whole films.
        # The stronger-conditioning knobs below are Chatterbox-only.
        if (not enabled() or language not in {"hindi", "hinglish"}
                or os.getenv("TTS_ENGINE", "").strip().lower() != "chatterbox"
                or len(text.split()) > 120 or len(text) > 900
                or not str(exc).startswith("Independent narration phrase QA failed: unresolved=")):
            raise
        print("Indic phrase repair exhausted. Rechecking the same short script with stronger text conditioning.",
              flush=True)
    # Both knobs are part of the phrase cache key. The original evidence
    # remains in its own QA directory. Recheck every phrase and the full track.
    with _settings(CHATTERBOX_CFG_WEIGHT="0.75", CHATTERBOX_EXAGGERATION="0.25"):
        return synth(text, directory, language=language, gender=gender, **options)
