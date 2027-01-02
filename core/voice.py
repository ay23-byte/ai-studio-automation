import asyncio
from functools import lru_cache
import hashlib
import inspect
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from core.config import VOICE_HINDI, VOICE_ENGLISH, VOICE_FEMALE, VOICE_ENGLISH_FEMALE
from core.ffmpeg_utils import ffmpeg_bin, ffprobe_bin  # honours FFMPEG_BINARY / FFPROBE_BINARY

# Edge TTS is an optional provider.  It used to be imported here at module level,
# so every caller that only needed voice *selection* (and every test module that
# imported this file) crashed with ModuleNotFoundError in lightweight workflows
# that do not install it.  The package is now loaded when speech is synthesised.
try:  # pragma: no cover - exercised through _edge_module()
    import edge_tts
except ImportError:  # the provider is simply not installed
    edge_tts = None


class VoiceProviderUnavailable(RuntimeError):
    """A narration provider cannot be used at all (missing package or binary).

    Unlike a transient service failure there is no point retrying it, so the
    provider cascade moves straight to the next provider.
    """


class VoiceTransportError(ConnectionError):
    """The installed service disconnected after bounded same-voice retries."""


def _transport_failure(exc):
    while exc is not None:
        if isinstance(exc, (TimeoutError, ConnectionError)) or type(exc).__name__ in {
                "ConnectionClosedBeforeAudio", "ServerDisconnectedError", "ClientConnectionResetError"}:
            return True
        exc = exc.__cause__
    return False


def _edge_module():
    """Return the edge-tts module, or raise a clear, actionable error."""
    if edge_tts is None:
        raise VoiceProviderUnavailable(
            "Edge TTS is not installed in this environment. Install it with "
            "'pip install edge-tts' (it is included in requirements.txt and "
            "requirements-ci.txt), or set TTS_ENGINE to another provider.")
    return edge_tts


def provider_status() -> dict:
    """Which narration providers can run here; used by diagnostics, never raises."""
    import importlib.util
    import shutil
    try:
        chatterbox = importlib.util.find_spec("chatterbox") is not None
    except (ImportError, ValueError):
        chatterbox = False
    try:
        kokoro = (importlib.util.find_spec("kokoro_onnx") is not None
                  and all(Path(os.getenv(k, "")).is_file()
                          for k in ("KOKORO_MODEL_PATH", "KOKORO_VOICES_PATH")))
    except (ImportError, ValueError, OSError):
        kokoro = False
    return {
        "kokoro": kokoro,
        "edge": edge_tts is not None,
        "nvidia_magpie": bool(os.getenv("NVIDIA_API_KEY", "").strip()),
        "chatterbox": chatterbox,
        "espeak-ng": shutil.which("espeak-ng") is not None,
    }

# Voice that actually produced the last Edge narration (a fallback voice may differ
# from the configured one); written to narration_synthesis_report.json.
_LAST_EDGE_VOICE = None
_LAST_EDGE_FAILURES = []     # one line per Edge voice that gave up, for the synthesis report

_CHATTERBOX_MODEL = None

def pick_voice(language="hindi", gender="male"):
    # Explicit voice selection makes auditions reproducible.
    override = os.getenv("TTS_VOICE", "").strip()
    if override:
        return override
    if language == "english":
        return VOICE_ENGLISH_FEMALE if gender == "female" else VOICE_ENGLISH
    if gender == "female":
        return VOICE_FEMALE
    return VOICE_HINDI

def _sentences(text):
    """Split narration at sentence boundaries, including Hindi danda punctuation."""
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    return [piece for piece in _sentence_pieces(clean) if _speakable(piece)]


def _sentence_pieces(clean):
    # A piece with no letter or digit ("...", a stray dash or quote) has nothing to say. Edge TTS
    # answers such text with "No audio was received", which no retry can cure.
    # ``_sentences`` leaves it out; the phrase builder still has to count its words.
    return [s.strip() for s in re.split(r"(?<=[।!?])\s+|(?<=[.!?])\s+", clean)]


def _speakable(text):
    """True when the text holds at least one letter or digit."""
    import unicodedata
    return any(unicodedata.category(char)[0] in "LN" for char in str(text or ""))


_PLAIN_PUNCTUATION = set(".,?!;:'-%\u0964")


def _plain_speech_text(text):
    """The same words with every symbol a speech service may refuse removed.

    Letters, marks and digits of any script are kept, with spaces and basic punctuation.
    """
    import unicodedata
    kept = []
    for char in str(text or ""):
        kind = unicodedata.category(char)[0]
        if kind in "LMN" or char in _PLAIN_PUNCTUATION:
            kept.append(char)
        elif kind in "ZPS" or char.isspace():
            kept.append(" ")
    return re.sub(r"\s+", " ", "".join(kept)).strip()


def _short_error(exc, limit=50):
    """The root cause of a provider error as ``Type: message``, short enough for a notice."""
    cause = exc.__cause__ or exc
    return f"{type(cause).__name__}: {' '.join(str(cause).split())[:limit]}"


def _matrix_span_split(chunks, language):
    """Split paced chunks with the qualified matrix phrase rules.

    PN-015/PN-016 verified Edge Indic narration synthesized per sentence with
    ``hinglish_phrases`` (multi-word English spans decoded separately, single
    loanwords kept in Hindi context; conditional/topic splits included).
    Production paced chunks merge sentences to 220 chars; applying the same
    splitters keeps every production phrase inside the verified envelope.
    Join-preserving per chunk; authored pauses stay on the last piece.
    """
    from src.narration_hindi_pronunciation import hinglish_phrases

    splitter = hinglish_phrases
    split = []
    for chunk, pause in chunks:
        pieces = splitter(_sentences(chunk))
        if pieces and " ".join(pieces) == chunk:
            split.extend((piece, 0.0) for piece in pieces[:-1])
            split.append((pieces[-1], pause))
        else:
            split.append((chunk, pause))
    return split


def _paced_chunks(text, max_chars=220, language=None, breaks=None, *, matrix_split=None):
    """``(phrase, authored pause after it)`` rows; see ``_speech_chunks``.

    ``breaks`` maps a number of spoken words to the seconds of silence the script asks for
    there (``core.edit_rhythm.voice_breaks``). A phrase always ends at such a point. The
    words and their order never change, only where the phrases are divided.

    ``matrix_split`` forces the qualified-matrix span split on/off instead of
    deriving it from the ambient ``TTS_ENGINE`` env. Verification callers must
    pass it from the synthesis report's recorded engine: the packaging
    process does not inherit the build step's env, and env-derived chunking
    there recomputes a different phrase count than was synthesized
    (probes 51276850971/51294274760 failed identity verification that way).
    """
    breaks = {int(words): float(seconds) for words, seconds in (breaks or {}).items()}
    chunks, current = [], ""
    current_language, spoken = None, 0
    hinglish = str(language or "").strip().lower() == "hinglish"
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    for sentence in (_sentence_pieces(clean) if clean else []):
        spoken += len(sentence.split())
        if _speakable(sentence):
            sentence_language = _chatterbox_language_id(sentence, "hinglish") if hinglish else None
            candidate = f"{current} {sentence}".strip()
            language_changed = bool(current and hinglish and sentence_language != current_language)
            if current and (len(candidate) > max_chars or language_changed):
                chunks.append((current, 0.0))
                current = sentence
                current_language = sentence_language
            else:
                current = candidate
                if current_language is None:
                    current_language = sentence_language
        if spoken in breaks and current:
            chunks.append((current, breaks[spoken]))
            current, current_language = "", None
    if current:
        chunks.append((current, 0.0))
    # Qualified Edge Indic programmes (Hindi/Hinglish) are verified
    # phrase-by-phrase with the pinned Qwen decoder under the acceptance
    # matrix's sentence/span rules; apply the same splitters here so
    # production phrases stay inside that envelope. Chatterbox and English
    # chunking are unchanged.
    indic = hinglish or str(language or "").strip().lower() == "hindi"
    if matrix_split is None:
        matrix_split = os.getenv("TTS_ENGINE", "").strip().lower() == "edge"
    if indic and matrix_split:
        chunks = _matrix_span_split(chunks, language)
    return chunks


def _speech_chunks(text, max_chars=220, language=None, breaks=None, *, matrix_split=None):
    """Group sentences without mixing Chatterbox language IDs in Hinglish chunks.

    A mixed Hindi-English sentence stays intact and uses the Hindi token. Adjacent
    English-only sentences are kept in a separate chunk so they use the English token.
    """
    return [chunk for chunk, _ in _paced_chunks(text, max_chars, language, breaks,
                                                matrix_split=matrix_split)]


def parse_pronunciation_map(raw=None):
    """Parse and validate ``TTS_PRONUNCIATION_MAP`` strictly.

    Invalid configuration must fail early (doctor/preflight and the
    production narration session call this before synthesizing), never
    silently disable pronunciation overrides mid-build. Returns {} for an
    unset/blank value.
    """
    if raw is None:
        raw = os.getenv("TTS_PRONUNCIATION_MAP", "")
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        mapping = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"TTS_PRONUNCIATION_MAP is not valid JSON ({exc}); expected an object "
            'such as {"GPU": "G P U"}.') from exc
    if not isinstance(mapping, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in mapping.items()):
        raise ValueError("TTS_PRONUNCIATION_MAP must be a JSON object mapping strings to strings.")
    return mapping


def _voice_licensing_record(engine, reported_voice):
    """Resolve and assess the voice identity a build is about to publish with.

    Mission 03 items 25/26. Observational by default: the release gate is where an
    unauthorized engine blocks. Recording it here means the digest, installed model
    version and authorization state travel with the narration report instead of
    being reconstructed (or lost) at publish time.
    """
    try:
        from src.voice_licensing import assessment, resolve
        reference = _chatterbox_reference_audio() if engine == "chatterbox" else None
        identity = resolve(engine, voice=reported_voice, reference_path=reference)
        return {**identity, **assessment(identity)}
    except Exception as exc:  # pragma: no cover - observability must not break a render
        return {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}


def _delivery_intent_rows(chunks, language):
    """Record the intended cue and whether the profile affects synthesis."""
    try:
        from src.narration_delivery import resolve
        from core.edge_delivery import active
        profile = os.getenv("TTS_DELIVERY_PROFILE", "balanced")
        rows = []
        total = len(chunks)
        for index, chunk in enumerate(chunks):
            row = resolve(str(chunk), profile=profile, position=index, total=total)
            rows.append({"cue": row["cue"], "intent": row["intent"],
                         "declared_profile": row["declared_profile"],
                         "declared_profile_acoustic": bool(active()) or row["declared_profile_acoustic"]})
        return rows
    except Exception as exc:  # pragma: no cover - observability must not break a render
        return [{"error": f"{type(exc).__name__}: {str(exc)[:120]}"}]


def shipped_pronunciation_map(language=None, overrides=None):
    """Effective spoken-form mapping for a language.

    Layer order is deliberate and deterministic: the repository's categorized lexicon
    (``config/pronunciation_lexicon.json``) first, then ``TTS_PRONUNCIATION_MAP`` so a
    channel can correct a word without a code change, then in-code ``overrides`` for a
    single build. A malformed lexicon raises instead of quietly synthesizing with no
    vocabulary -- the same fail-early rule ``parse_pronunciation_map`` uses, because a
    pronunciation dictionary that silently disappears produces exactly the
    mispronunciation this mission exists to eliminate. ``PRONUNCIATION_LEXICON=off`` is
    the explicit opt-out, and it is recorded in the report rather than hidden.
    """
    mapping = {}
    disabled = os.getenv("PRONUNCIATION_LEXICON", "").strip().lower() in {"off", "0", "false", "none"}
    if language and not disabled:
        from src.pronunciation_lexicon import resolve_map
        from core.studio_feedback import memory
        mapping = dict(resolve_map(str(language).strip().lower(), data=None))
        mapping.update(memory(str(language).strip().lower()))
    for source, spoken in parse_pronunciation_map().items():
        mapping[source] = spoken
    for source, spoken in (overrides or {}).items():
        if isinstance(source, str) and isinstance(spoken, str) and source.strip() and spoken.strip():
            mapping[source.strip()] = spoken.strip()
    return mapping


def _apply_pronunciation_map(text, mapping=None, language=None):
    """Apply word/phrase pronunciation substitutions.

    With no explicit ``mapping`` the shipped lexicon for ``language`` is used, plus
    ``TTS_PRONUNCIATION_MAP`` (see ``shipped_pronunciation_map``). Callers that pass a
    mapping keep the historical tolerant behaviour.
    """
    if mapping is None:
        # Env configuration is strict: invalid JSON fails before synthesis
        # (see parse_pronunciation_map / doctor / production_session).
        mapping = shipped_pronunciation_map(language)
    elif isinstance(mapping, dict):
        # Explicit in-code mappings stay tolerant: entries that are not
        # string->string are skipped, never applied half-parsed.
        mapping = {key: value for key, value in mapping.items()
                   if isinstance(key, str) and isinstance(value, str)}
    else:
        mapping = {}
    # Apply all overrides in a single pass: a replacement must never trigger
    # a second override. Unicode letters and combining marks are word parts.
    import unicodedata
    result = str(text or "")
    entries = {}
    for source, spoken in mapping.items():
        if not isinstance(source, str) or not isinstance(spoken, str):
            continue
        source = source.strip()
        if source and spoken.strip():
            entries.setdefault(source.casefold(), (source, spoken))
    if not entries:
        return result
    pattern = re.compile("|".join(re.escape(source) for source, _ in
                                  sorted(entries.values(), key=lambda item: -len(item[0]))),
                         re.IGNORECASE)
    def word_part(char):
        return bool(char) and (char == "_" or unicodedata.category(char)[0] in "LMN")
    def replace(match):
        left = result[match.start()-1] if match.start() else ""
        right = result[match.end()] if match.end() < len(result) else ""
        if word_part(left) or word_part(right):
            return match[0]
        entry = entries.get(match[0].casefold())
        return entry[1] if entry is not None else match[0]
    return pattern.sub(replace, result)


def _phrase_ending(chunk):
    """Recognize terminal punctuation even inside closing quotes or brackets."""
    return str(chunk or "").rstrip().rstrip("\"'”’»)]}").rstrip()


def _pause_after(chunk):
    """Bounded punctuation-sensitive pauses; optional documentary prosody."""
    phrase = _phrase_ending(chunk)
    ending = phrase[-1:]
    if phrase.endswith(("...", "…")):
        base = 0.38
    elif ending in ("?", "؟"):
        base = 0.30
    elif ending == "!":
        base = 0.28
    elif ending in (".", "।", "॥"):
        base = 0.26
    elif ending in (",", ";", ":", "،"):
        base = 0.18
    else:
        base = 0.12
    if os.getenv("TTS_PROSODY_PROFILE", "").strip().lower() == "documentary":
        # A short additional settling pause after a dense explanatory phrase.
        if ending in (".", "।", "॥", "?", "؟") and len(phrase.split()) >= 20:
            base += 0.06
    if os.getenv("TTS_PROSODY_PROFILE", "").strip().lower() == "contextual":
        base += _contextual_delivery(chunk)[4]
    try:
        scale = float(os.getenv("TTS_PAUSE_SCALE", "1.0") or 1.0)
        scale = max(0.25, min(scale, 1.5)) if math.isfinite(scale) else 1.0
    except ValueError:
        scale = 1.0
    return round(base * scale, 3)


def _spread(name, default, low, high):
    """Bounded, env-tunable variation width; invalid or non-finite means default."""
    raw = os.getenv(name, "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        return default
    if not math.isfinite(value):
        return default
    return max(low, min(high, value))


def _blend_delivery(baseline, suggestion, spread, unit):
    """Configured baseline plus a bounded contextual delta.

    Explicit TTS_RATE/TTS_PITCH settings become the delivery baseline under
    the contextual profile instead of suppressing contextual delivery (the
    confirmed production prosody defect). The contextual suggestion is
    applied as a delta clamped to ``spread`` units around the baseline, so
    the configured anchor always stays audible. An unparseable baseline is
    passed through unchanged so behaviour matches the previous raw passthrough.
    """
    try:
        base = float(re.sub(r"[^0-9.+-]", "", str(baseline)))
        sugg = float(re.sub(r"[^0-9.+-]", "", str(suggestion)))
    except ValueError:
        return baseline
    if not (math.isfinite(base) and math.isfinite(sugg)):
        return baseline
    delta = max(-spread, min(spread, sugg - base))
    return f"{int(round(base + delta)):+d}{unit}"


def _prosody(i, n, sentence):
    """Select native rate and pitch before synthesis and checkpoint lookup."""
    from core.edge_delivery import active, phrase as edge_phrase
    cadence = active()
    if cadence:
        return edge_phrase(cadence, i, n, _contextual_delivery(sentence)[0])
    rate, pitch = os.getenv("TTS_RATE", "+3%"), os.getenv("TTS_PITCH", "+0Hz")
    phrase = _phrase_ending(sentence)
    question = phrase.endswith(("?", "؟"))
    if i == 0:
        rate = os.getenv("TTS_OPENING_RATE", "+2%")
    if question:
        pitch = "+1Hz"
    if i == n - 1:
        rate = os.getenv("TTS_CLOSING_RATE", "+3%")
    profile = os.getenv("TTS_PROSODY_PROFILE", "").strip().lower()
    if profile == "contextual":
        _, _, suggested_rate, suggested_pitch, _ = _contextual_delivery(sentence)
        if os.getenv("TTS_FIXED_DELIVERY", "").strip() == "1":
            # Intentionally flat delivery: explicit settings used exactly as
            # configured (the PN-015/PN-016 qualified envelope stays exact).
            return rate, os.getenv("TTS_PITCH") or pitch
        explicit_rate = any(os.getenv(key) for key in ("TTS_RATE", "TTS_OPENING_RATE" if i == 0 else "TTS_CLOSING_RATE" if i == n - 1 else "TTS_RATE"))
        baseline_rate = rate if explicit_rate else suggested_rate
        baseline_pitch = os.getenv("TTS_PITCH") or suggested_pitch
        if explicit_rate:
            baseline_rate = _blend_delivery(
                baseline_rate, suggested_rate,
                _spread("TTS_CONTEXTUAL_RATE_SPREAD", 3.0, 0.0, 6.0), "%")
        if os.getenv("TTS_PITCH"):
            baseline_pitch = _blend_delivery(
                baseline_pitch, suggested_pitch,
                _spread("TTS_CONTEXTUAL_PITCH_SPREAD", 2.0, 0.0, 4.0), "Hz")
        return baseline_rate, baseline_pitch
    if profile != "documentary":
        return rate, pitch
    # Explicit provider settings retain priority; only adjust default delivery.
    # Digits and dense explanatory phrases receive a modest slower rate.
    explicit_rate = any(key and os.getenv(key) for key in (
        "TTS_RATE", "TTS_OPENING_RATE" if i == 0 else "",
        "TTS_CLOSING_RATE" if i == n - 1 else ""))
    if not explicit_rate:
        if re.search(r"\d", phrase) or len(phrase.split()) >= 20:
            rate = "-3%"
        elif question:
            rate = "-1%"
    if not os.getenv("TTS_PITCH") and question:
        pitch = "+2Hz"
    elif os.getenv("TTS_PITCH"):
        pitch = os.getenv("TTS_PITCH")
    return rate, pitch


async def _synth_edge(text, voice, rate, pitch, path):
    # Edge TTS occasionally returns NoAudioReceived during transient service/network
    # failures. Retry before giving up so one temporary response does not kill a build.
    last_error = None
    # Opt-in deterministic English spoken forms (Batch B2); authored text,
    # captions and the gate's expected transcript are unchanged, and the
    # exact score still decides (digits and number words canonicalize equal).
    if not voice.startswith("hi-IN-"):
        text = _english_spoken_forms(text)
    # Opt-in, contrast-qualified spoken input only. Preserve authored text,
    # report hashes, captions and the exact oral/nasal lexical distinction.
    policy=os.getenv("STUDIO_HINDI_TTS_PRONUNCIATION_POLICY","").strip()
    if policy and voice.startswith("hi-IN-"):
        from src.narration_hindi_pronunciation import provider_text
        text=provider_text(text,policy)
        # Spoken-form loanwords (the Chatterbox Hindi-token plan): the Hindi
        # voice reading Latin final consonants is routinely misheard by the
        # independent decoder (whip->with, Drop->draw in probes 51138604979 /
        # 51146374279). An explicit native-script spelling gives clean
        # acoustics; authored text, hashes and the gate's expected
        # transcript are unchanged, and the exact score still decides.
        text=_chatterbox_spoken_text(text, "hi")
        if os.getenv("STUDIO_HINGLISH_EDGE_POLICY"):
            from src.narration_hindi_pronunciation import fixed_hinglish_voice, hinglish_provider_text
            if not fixed_hinglish_voice(voice):
                raise ValueError("Unexpected Hinglish narrator")
            text = hinglish_provider_text(text)
    provider = _edge_module()  # a missing package is not retried
    for attempt in range(3):
        try:
            # The service streams over a websocket with no deadline of its own; a
            # stalled connection would otherwise hold the build until the job is killed.
            await asyncio.wait_for(
                provider.Communicate(text, voice, rate=rate, pitch=pitch).save(str(path)),
                timeout=float(os.getenv("EDGE_TTS_TIMEOUT_SECONDS", "90") or 90))
            if path.exists() and path.stat().st_size > 0:
                return
            raise RuntimeError("Edge TTS returned an empty audio file.")
        except Exception as exc:
            last_error = exc
            path.unlink(missing_ok=True)
            if attempt < 2:
                await asyncio.sleep(2 ** (attempt + 1))
    raise RuntimeError(
        f"Edge TTS failed after 3 attempts for voice {voice}: {last_error}"
    ) from last_error

def trim_edge_silence(wav, threshold_db=-48.0, keep_seconds=0.03):
    """Remove silence from the two ENDS of a 16-bit PCM WAV; pauses inside are never touched.

    Edge TTS appends about a second of digital silence to every phrase; joined over 100+
    phrases that is minutes of dead air. The previous FFmpeg ``silenceremove`` filter with
    ``stop_periods=1`` did not trim the end: it stopped at the FIRST pause of 0.12 s, so every
    phrase lost everything after its first comma or full stop. Trimming is done here on the
    samples so the result does not depend on the FFmpeg version.

    Returns {"source_seconds", "kept_seconds", "removed_start_seconds", "removed_end_seconds"}.
    """
    import wave

    import numpy as np

    with wave.open(str(wav), "rb") as handle:
        params = handle.getparams()
        raw = handle.readframes(params.nframes)
    if params.sampwidth != 2:
        raise ValueError(f"Narration WAV must be 16-bit PCM, got {params.sampwidth * 8}-bit.")
    samples = np.frombuffer(raw, dtype="<i2").reshape(-1, params.nchannels)
    total = len(samples)
    source_seconds = total / float(params.framerate or 1)
    if not total:
        return {"source_seconds": 0.0, "kept_seconds": 0.0, "removed_start_seconds": 0.0, "removed_end_seconds": 0.0}
    limit = 32768.0 * (10.0 ** (float(threshold_db) / 20.0))
    loud = np.flatnonzero(np.abs(samples.astype(np.int32)).max(axis=1) > limit)
    if not len(loud):                     # nothing audible: leave the file for the caller to reject
        return {"source_seconds": round(source_seconds, 3), "kept_seconds": round(source_seconds, 3),
                "removed_start_seconds": 0.0, "removed_end_seconds": 0.0}
    margin = int(float(keep_seconds) * params.framerate)
    first = max(0, int(loud[0]) - margin)
    last = min(total, int(loud[-1]) + 1 + margin)
    if first > 0 or last < total:
        with wave.open(str(wav), "wb") as handle:
            handle.setparams(params)
            handle.writeframes(samples[first:last].tobytes())
    return {"source_seconds": round(source_seconds, 3),
            "kept_seconds": round((last - first) / float(params.framerate), 3),
            "removed_start_seconds": round(first / float(params.framerate), 3),
            "removed_end_seconds": round((total - last) / float(params.framerate), 3)}


def _to_wav(mp3, wav):
    """Decode one synthesised phrase to mono 44.1 kHz PCM and trim the silence at its two ends."""
    subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(mp3),
                    "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le",
                    str(wav)], check=True, timeout=render_timeout())
    return trim_edge_silence(wav)


class NarrationIncompleteError(RuntimeError):
    """The synthesised audio is too short to contain the words it was given."""


def _spoken_characters(text) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def check_narration_complete(sentences, durations):
    """Refuse narration whose audio cannot contain its text.

    Natural speech runs at roughly 12-20 characters a second (150-200 words a minute).
    Audio far shorter than that for its text means words were dropped: a truncated provider
    response, or a trim that cut into the speech. Limits: ``NARRATION_MAX_CHARS_PER_SECOND``
    (26) over the whole narration, and one and a half times that for any single phrase of
    60 characters or more.

    Returns {"characters", "words", "speech_seconds", "characters_per_second", "words_per_minute"}.
    """
    sentences = list(sentences)
    durations = list(durations)
    if not sentences or len(sentences) != len(durations):
        raise NarrationIncompleteError(
            "Narration did not return exactly one audio phrase for every text phrase.")
    try:
        durations = [float(duration) for duration in durations]
    except (TypeError, ValueError, OverflowError) as exc:
        raise NarrationIncompleteError("A narration phrase has an invalid duration.") from exc
    if any(not math.isfinite(duration) or duration <= 0 for duration in durations):
        raise NarrationIncompleteError("A narration phrase has a missing or invalid duration.")
    try:
        limit = float(os.getenv("NARRATION_MAX_CHARS_PER_SECOND", "26") or 26)
    except ValueError:
        limit = 26.0
    if not math.isfinite(limit):
        limit = 26.0
    limit = max(10.0, limit)
    characters = sum(_spoken_characters(sentence) for sentence in sentences)
    words = sum(len(str(sentence).split()) for sentence in sentences)
    seconds = float(sum(durations))
    if not math.isfinite(seconds):
        raise NarrationIncompleteError("Narration has a non-finite total duration.")
    rate = characters / seconds if seconds > 0 else float("inf")
    if characters and rate > limit:
        raise NarrationIncompleteError(
            f"Narration audio is too short for its text: {characters} characters ({words} words) in "
            f"{seconds:.1f} s is {rate:.0f} characters a second; speech runs at 12-20. "
            "Part of the narration was not spoken. Refusing to build a documentary with missing narration.")
    for index, (sentence, duration) in enumerate(zip(sentences, durations), start=1):
        size = _spoken_characters(sentence)
        if size >= 60 and (duration <= 0 or size / duration > limit * 1.5):
            raise NarrationIncompleteError(
                f"Narration phrase {index} of {len(sentences)} is too short for its text: {size} characters "
                f"in {duration:.2f} s. Part of the phrase was not spoken: {str(sentence)[:90]!r}")
    return {"characters": characters, "words": words, "speech_seconds": round(seconds, 3),
            "characters_per_second": round(rate, 2) if seconds > 0 else None,
            "words_per_minute": round(words / seconds * 60.0, 1) if seconds > 0 else None}


def _dur(path):
    return float(subprocess.check_output(
        [ffprobe_bin(), "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)], timeout=PROBE_TIMEOUT).strip())


def _file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _screen_narration_audio(path, *, label, characters=0):
    """Decode a whole WAV and reject missing, corrupt or effectively silent audio.

    FFmpeg downmixes to the same mono output used by the editor and counts decoded
    samples. A very permissive signal-duration bound catches obvious silence-padded
    or tiny responses; it cannot recognise words, distinguish speech from a tone,
    or certify the requested voice. Human listening and audio QA are still required.
    """
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            raise NarrationIncompleteError(f"{label} audio is missing or empty.")
        result = subprocess.run(
            [ffmpeg_bin(), "-hide_banner", "-nostats", "-loglevel", "info", "-xerror",
             "-i", str(path), "-map", "0:a:0", "-vn", "-af",
             "aresample=16000,aformat=sample_fmts=s16:channel_layouts=mono,"
             "silencedetect=noise=-55dB:d=0.05,volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, timeout=render_timeout(),
        )
    except FileNotFoundError as exc:
        from core.ffmpeg_utils import FFmpegUnavailable
        raise FFmpegUnavailable("FFmpeg is required to screen narration before rendering.") from exc
    except subprocess.TimeoutExpired as exc:
        from core.ffmpeg_utils import FFmpegTimeout
        raise FFmpegTimeout(f"{label} audio screening timed out.") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise NarrationIncompleteError(f"{label} audio could not be decoded for screening.") from exc
    if result.returncode != 0:
        raise NarrationIncompleteError(f"{label} audio is corrupt or could not be decoded completely.")
    log = result.stderr or ""
    sample_counts = re.findall(r"n_samples:\s*(\d+)", log)
    peaks = re.findall(r"max_volume:\s*(-?inf|-?[\d.]+)\s*dB", log, flags=re.IGNORECASE)
    starts = re.findall(r"silence_start:\s*(-?[\d.]+)", log)
    silence_durations = re.findall(r"silence_duration:\s*([\d.]+)", log)
    try:
        samples = int(sample_counts[-1])
        peak = float(peaks[-1])
        seconds = samples / 16000.0
        silent_seconds = sum(float(value) for value in silence_durations)
    except (IndexError, ValueError, OverflowError) as exc:
        raise NarrationIncompleteError(f"{label} audio screening did not return complete measurements.") from exc
    if (samples <= 0 or not math.isfinite(peak) or not math.isfinite(silent_seconds)
            or len(starts) != len(silence_durations) or silent_seconds > seconds + 0.15):
        raise NarrationIncompleteError(f"{label} audio screening did not return valid measurements.")
    active_seconds = max(0.0, seconds - silent_seconds)
    # An implausibly high 100 characters per second of non-silent signal is
    # still allowed. This is only an early rejection, not transcription or VAD.
    minimum_active = max(0.05, max(0, int(characters)) / 100.0)
    if peak <= -55.0 or active_seconds + 0.001 < minimum_active:
        raise NarrationIncompleteError(
            f"{label} audio is silent or contains too little audible signal for its text.")
    return {"decoded_seconds": seconds, "non_silent_seconds": active_seconds,
            "peak_dbfs": peak, "silence_threshold_dbfs": -55.0}


def _join(wavs, pauses, out, speed=1.0, *, scene_gaps=None):
    inputs, filters = [], []
    for i, wav in enumerate(wavs):
        inputs += ["-i", str(wav)]
        pad = f",apad=pad_dur={pauses[i]:.3f}" if pauses[i] > 0 else ""
        # Ease the onset after a silent news break before mastering. Keep
        # every sample and never fade the interior phrases of a scene.
        onset = ",afade=t=in:d=0.060:curve=hsin" if scene_gaps and i and scene_gaps[i-1] else ""
        filters.append(f"[{i}:a]aresample=44100,atempo={max(0.5, min(float(speed), 2.0)):.3f}{onset}{pad}[a{i}]")
    filters.append("".join(f"[a{i}]" for i in range(len(wavs))) +
                   f"concat=n={len(wavs)}:v=0:a=1[cat]")
    # Keep documentary speech present without crushing its natural dynamics.
    try:
        ratio = max(1.0, min(float(os.getenv("VOICE_COMPRESSOR_RATIO", "2.2")), 5.0))
        makeup = max(0.0, min(float(os.getenv("VOICE_COMPRESSOR_MAKEUP_DB", "1.0")), 6.0))
    except ValueError:
        ratio, makeup = 2.2, 1.0
    filters.append(f"[cat]highpass=f=70,acompressor=threshold=-20dB:ratio={ratio:.2f}:attack=8:release=100:makeup={makeup:.2f},loudnorm=I=-16:TP=-1.5:LRA=11[vo]")
    subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", *inputs,
                    "-filter_complex", ";".join(filters), "-map", "[vo]",
                    "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", str(out)], check=True, timeout=render_timeout())

def _chatterbox_device(torch):
    """Select an available CUDA device or retain the supported CPU path."""
    requested = os.getenv("CHATTERBOX_DEVICE", "auto").strip().lower()
    if requested not in {"auto", "cpu", "cuda"}:
        raise ValueError("CHATTERBOX_DEVICE must be auto, cpu or cuda")
    if requested == "cpu":
        return "cpu"
    available = torch.cuda.is_available()
    if requested == "cuda" and not available:
        raise VoiceProviderUnavailable("Chatterbox CUDA requested but CUDA is unavailable")
    return "cuda" if available else "cpu"


def _get_chatterbox():
    global _CHATTERBOX_MODEL
    if _CHATTERBOX_MODEL is None:
        import torch
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS
        torch.set_num_threads(max(1, int(os.getenv("CHATTERBOX_TORCH_THREADS", "4"))))
        # Keep inter-op parallelism bounded; repeated tiny worker pools can slow
        # CPU-only inference and oversubscribe GitHub's hosted runner.
        try:
            torch.set_num_interop_threads(max(1, int(os.getenv("CHATTERBOX_TORCH_INTEROP_THREADS", "1"))))
        except RuntimeError:
            # PyTorch only permits setting this before its first inter-op work.
            pass
        # PyPI releases of chatterbox-tts may not expose the newer t3_model
        # parameter. Pass it only when the installed version supports it.
        device = _chatterbox_device(torch)
        print(f"Chatterbox inference device: {device}", flush=True)
        loader = ChatterboxMultilingualTTS.from_pretrained
        loader_params = inspect.signature(loader).parameters
        if "t3_model" in loader_params:
            _CHATTERBOX_MODEL = loader(device=device, t3_model="v3")
        else:
            print(
                "Installed Chatterbox version does not support t3_model; "
                "loading its default multilingual checkpoint."
            )
            _CHATTERBOX_MODEL = loader(device=device)
    return _CHATTERBOX_MODEL

def _chatterbox_language_id(text, language):
    """Select the Chatterbox multilingual language from the phrase's actual script.

    Hinglish is authored with Hindi words in Devanagari and English words/terms
    in Latin script. Chatterbox accepts one language_id per phrase, so Hindi-
    dominant phrases must use its Hindi model rather than being sent as English.
    """
    selected = str(language or "").strip().lower()
    if selected == "english":
        return "en"
    if selected == "hindi":
        return "hi"
    devanagari = sum(1 for char in str(text) if "\u0900" <= char <= "\u097f" and char.isalpha())
    # Any Hindi-script word requires the Hindi token; Latin-heavy technical
    # vocabulary must not force mixed Hindi-English phrases into English mode.
    return "hi" if devanagari else "en"


_LAST_CHATTERBOX_LANGUAGES = []




def _chatterbox_reference_audio():
    """Resolve the optional private reference recording for voice-conditioned TTS."""
    configured = os.getenv("CHATTERBOX_REFERENCE_AUDIO_PATH", "").strip()
    required = os.getenv("CHATTERBOX_REFERENCE_REQUIRED", "0").strip().lower() in ("1", "true", "yes")
    if not configured:
        if required:
            raise RuntimeError(
                "CHATTERBOX_REFERENCE_REQUIRED is enabled but CHATTERBOX_REFERENCE_AUDIO_PATH is empty.")
        return None
    reference = Path(configured).expanduser()
    if not reference.is_file() or reference.stat().st_size < 1024:
        if required:
            raise RuntimeError(
                f"Required Chatterbox reference audio is missing or empty: {reference}")
        print(f"Chatterbox reference audio not found; using default speaker: {reference}", flush=True)
        return None
    return reference


def _reference_digest(path, identity=None):
    """Content hash of the reference recording.

    This is deliberately not memoised on ``stat`` metadata.  An in-place rewrite
    of the same size inside one filesystem timestamp tick leaves
    ``(dev, ino, size, mtime_ns, ctime_ns)`` unchanged, so a metadata-keyed
    cache returned the previous speaker's fingerprint and reused its cached
    phrases.  Hashing a few megabytes per phrase signature costs milliseconds.
    """
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def chatterbox_reference_fingerprint():
    reference = _chatterbox_reference_audio()
    if reference is None:
        return "default-speaker"
    path = reference.resolve()
    stat = path.stat()
    return _reference_digest(path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))


# Spell common loanwords and initialisms for Chatterbox's Hindi token.
# Keep the original script for subtitle alignment and the English token for English phrases.
CHATTERBOX_PRONUNCIATION_VERSION = "5"
_HINDI_LOANWORDS = {
    "quantum": "क्वांटम", "physics": "फ़िज़िक्स", "technology": "टेक्नोलॉजी",
    # Common science loanwords: explicitly plan the Hindi-script spoken form.
    # Original authored text and captions are not rewritten.
    "light": "लाइट", "air": "एयर", "sound": "साउंड", "motion": "मोशन",
    "heat": "हीट", "water": "वॉटर", "plant": "प्लांट", "plants": "प्लांट्स",
    "force": "फ़ोर्स", "mass": "मास", "speed": "स्पीड", "pressure": "प्रेशर",
    "temperature": "टेम्परेचर", "science": "साइंस", "sensor": "सेंसर",
    "sensors": "सेंसर्स", "satellite": "सैटेलाइट",
    "satellites": "सैटेलाइट्स", "mission": "मिशन", "launch": "लॉन्च",
    "data": "डेटा", "energy": "एनर्जी", "electron": "इलेक्ट्रॉन",
    "electrons": "इलेक्ट्रॉन्स", "frequency": "फ़्रीक्वेंसी", "laser": "लेज़र",
    "research": "रिसर्च", "government": "गवर्नमेंट", "inflation": "इन्फ़्लेशन",
    "ISRO": "इसरो", "NASA": "नासा", "AI": "ए आई", "API": "ए पी आई",
    "GPU": "जी पी यू", "CPU": "सी पी यू", "GDP": "जी डी पी", "RBI": "आर बी आई",
    "GPS": "जी पी एस", "GNSS": "जी एन एस एस", "ESA": "ई एस ए",
    "einstein": "आइंस्टाइन", "relativity": "रिलेटिविटी", "cesium": "सीज़ियम",
    "caesium": "सीज़ियम", "rubidium": "रुबिडियम", "microsecond": "माइक्रोसेकंड",
    "microseconds": "माइक्रोसेकंड्स",
    "whip": "व्हिप", "whips": "व्हिप्स", "drop": "ड्रॉप", "drops": "ड्रॉप्स",
    "superposition": "सुपरपोज़िशन", "entanglement": "एनटैंगलमेंट",
    "thermodynamics": "थर्मोडायनैमिक्स", "entropy": "एंट्रॉपी",
    "semiconductor": "सेमीकंडक्टर", "nanoparticle": "नैनोपार्टिकल",
    "simulation": "सिम्युलेशन", "algorithm": "एल्गोरिदम",
    "neutron": "न्यूट्रॉन", "proton": "प्रोटॉन", "photon": "फ़ोटॉन",
    "magnetism": "मैग्नेटिज़्म", "diffraction": "डिफ़्रैक्शन",
    "interference": "इंटरफ़ियरेंस", "amplitude": "ऐम्प्लिट्यूड",
    "wavelength": "वेवलेंथ", "gravity": "ग्रैविटी",
    "MRI": "एम आर आई", "DNA": "डी एन ए", "RNA": "आर एन ए",
    "LED": "एल ई डी", "SEM": "एस ई एम", "TEM": "टी ई एम",
    "RAM": "रैम", "USB": "यू एस बी",
}
# Conservative contextual rules; isolated homographs remain unchanged.
_HINDI_CONTEXT_PHRASES = {
    "quantum mechanics": "क्वांटम मेकैनिक्स",
    "condensed matter": "कंडेन्स्ड मैटर",
    "statistical mechanics": "स्टैटिस्टिकल मेकैनिक्स",
    "molecular dynamics": "मॉलिक्यूलर डायनैमिक्स",
    "machine learning": "मशीन लर्निंग",
    "neural network": "न्यूरल नेटवर्क",
    "lead metal": "लेड मेटल",
    "lead poisoning": "लेड पॉइज़निंग",
    "live stream": "लाइव स्ट्रीम",
    "live broadcast": "लाइव ब्रॉडकास्ट",
}
_HINDI_PROTECTED = re.compile(
    r"https?://[^\s]+|www\.[^\s]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"
    r"|[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+"
    r"|[A-Za-z]+[0-9]+[A-Za-z0-9]*|[0-9]+(?:\.[0-9]+)?[A-Za-z]+"
    r"|[A-Za-z]+(?:[=^*/][A-Za-z0-9.+-]+)+"
)
_HINDI_LOANWORD_PATTERN = re.compile(
    "|".join(re.escape(p) for p in sorted(_HINDI_CONTEXT_PHRASES, key=len, reverse=True))
    + r"|[A-Za-z]+", re.IGNORECASE)


def _english_spoken_forms(text):
    """Opt-in deterministic English spoken forms (Batch B2), authored text untouched.

    Uses core.spoken_numbers (numbers, thousands separators, decimals,
    percentages, four-digit years). The independent phrase QA canonicalizes
    digits and number words on both sides, so the spoken form never changes
    the lexical verdict. Percentages are the live defect class this fixes:
    a voice reading "12%" as bare "twelve" loses the percent word.
    """
    if os.getenv("TTS_ENGLISH_SPOKEN_FORMS", "").strip() != "1":
        return _expand_script_acronyms(text)
    from core.spoken_numbers import normalise_numbers
    # Separate catalogue fields before number expansion. Otherwise 2023ono
    # is pronounced as a word and the suffix G11 escapes number expansion.
    if os.getenv("TTS_ACRONYM_LETTER_SPELLING", "").strip() == "1":
        text = re.sub(r"\b((?i:supernova(?:\s+like)?|SN))\s+((?:19|20)\d{2})(?:-?([a-zA-Z]{1,3})| ([A-Z]{2,3}))\b",
                      lambda m: f"{m[1]} {m[2]} " + " ".join((m[3] or m[4]).upper()), text)
        text = re.sub(r"\bESO[ -]?(\d{1,3})[ -]?([A-Z])[ -]?(\d{1,4})\b",
                      r"E S O \1 \2 \3", text)
    return _expand_script_acronyms(normalise_numbers(text))


# Letter-spelled acronym delivery (Batch B4 evidence: run 51581237334 —
# the long-form build heard the script acronym STS realized as the word
# "stets"). Acronyms the engine reads letter-by-letter are deterministic;
# word-realized ones are not, and the decoder writes what it hears.
# Word-pronounced acronyms (NASA, NATO, ...) must never be spelled out,
# so expansion is restricted to a curated attested set, seeded exactly
# like the Devanagari lexicon. Authored scripts, captions and the gate's
# expected transcript are unchanged; the QA acronym rules
# (_script_acronyms one-letter drop, letter-run fold) cover the decoder
# noise on the letter-spelled audio.
_ACRONYM_LETTER_SPELLINGS = {
    # Keep flight identifiers and instrument names distinct from similar
    # words heard in documentary runs 53204227769 and 53204354565.
    "TLI": "T L I",
    "NIRCam": "N I R C A M",
    "P52": "P fifty-two",
    "ESA": "E S A",
    "STS": "S T S",
    # Run 52519953340 [6]: "your GPS map would miscalculate your physical
    # location" was spoken as the word "gips" and the recognizer wrote
    # "GPA's". GPS is said letter by letter in English, and the QA side already
    # compares the letter tokens exactly.
    "GPS": "G P S",
}


def _expand_script_acronyms(text):
    """Opt-in deterministic letter-spelling for curated script acronyms."""
    if os.getenv("TTS_ACRONYM_LETTER_SPELLING", "").strip() != "1":
        return text
    def replace(match):
        word = match[0]
        spelled = _ACRONYM_LETTER_SPELLINGS.get(word)
        return spelled if spelled else word
    return re.sub(r"\b(?:NIRCam|P52|[A-Z]{2,6})\b", replace, str(text or ""))


def _chatterbox_spoken_text(text, language_id):
    if language_id == "en":
        return _english_spoken_forms(text)
    if language_id != "hi":
        return text
    import unicodedata
    protected = [(m.start(), m.end()) for m in _HINDI_PROTECTED.finditer(text)]
    def word_part(char):
        return bool(char) and (char == "_" or unicodedata.category(char)[0] in "LMN")
    def replace(match):
        start, end = match.span()
        if any(start < right and end > left for left, right in protected):
            return match[0]
        if word_part(text[start-1] if start else "") or word_part(text[end] if end < len(text) else ""):
            return match[0]
        value = match[0]
        return _HINDI_CONTEXT_PHRASES.get(value.lower(),
            _HINDI_LOANWORDS.get(value, _HINDI_LOANWORDS.get(value.lower(), value)))
    return _HINDI_LOANWORD_PATTERN.sub(replace, text)


def _contextual_delivery(text):
    """Deterministic delivery cues, not inferred emotional state."""
    phrase = _phrase_ending(text)
    if re.search(r"\d", phrase) or len(phrase.split()) >= 20:
        return "explanation", 0.35, "-5%", "+0Hz", 0.08
    if phrase.endswith(("?", "؟")):
        return "question", 0.55, "-2%", "+2Hz", 0.06
    if phrase.endswith(("...", "…")):
        return "suspense", 0.55, "-6%", "-1Hz", 0.12
    if phrase.endswith("!"):
        return "emphasis", 0.60, "+0%", "+2Hz", 0.04
    if re.match(r"(?i)^(in conclusion|in summary|therefore|निष्कर्ष|इसलिए|अंत में)(?=\s|[,।:]|$)", phrase):
        return "conclusion", 0.40, "-4%", "-1Hz", 0.08
    return "narration", 0.45, "-1%", "+0Hz", 0.0


def _chatterbox_delivery_options(text):
    """Opt-in restrained expressiveness; no claim of emotion recognition."""
    profile = os.getenv("TTS_PROSODY_PROFILE", "").strip().lower()
    if profile not in {"documentary", "contextual"}:
        return {}
    phrase = _phrase_ending(text)
    if re.search(r"\d", phrase) or len(phrase.split()) >= 20:
        intensity = 0.35
    elif phrase.endswith(("...", "…")):
        intensity = 0.55
    elif phrase.endswith(("?", "؟", "!")):
        intensity = 0.60
    else:
        intensity = 0.45
    if profile == "contextual":
        intensity = _contextual_delivery(text)[1]
    override = os.getenv("CHATTERBOX_EXAGGERATION", "").strip()
    if override:
        intensity = float(override)
        if not math.isfinite(intensity) or not 0.25 <= intensity <= 0.75:
            raise ValueError("CHATTERBOX_EXAGGERATION must be between 0.25 and 0.75")
    return {"exaggeration": intensity}


def _synth_chatterbox(text, language, path, *, repair_cfg_weight=None, repair_exaggeration=None):
    """Generate immutable text; bounded explicit delivery overrides are for QA repair only."""
    if (repair_cfg_weight is None) != (repair_exaggeration is None):
        raise ValueError("Both repair delivery settings must be provided together")
    if repair_cfg_weight is not None and (
            type(repair_cfg_weight) not in (int, float)
            or type(repair_exaggeration) not in (int, float)
            or not 0.25 <= repair_cfg_weight <= 0.75
            or not 0.25 <= repair_exaggeration <= 0.75):
        raise ValueError("Repair delivery settings outside accepted bounds")
    import torchaudio
    model = _get_chatterbox()
    language_id = _chatterbox_language_id(text, language)
    reference = _chatterbox_reference_audio()
    generation_options = {
        "language_id": language_id,
        "cfg_weight": float(os.getenv("CHATTERBOX_CFG_WEIGHT", "0.3")),
    }
    delivery = _chatterbox_delivery_options(text)
    if repair_cfg_weight is not None:
        generation_options["cfg_weight"] = repair_cfg_weight
        delivery = dict(delivery, exaggeration=repair_exaggeration)
    if delivery:
        parameters = inspect.signature(model.generate).parameters
        if "exaggeration" not in parameters:
            raise VoiceProviderUnavailable("Installed Chatterbox does not expose exaggeration; disable documentary prosody or install a compatible version")
        generation_options.update(delivery)
    if reference is not None:
        generation_options["audio_prompt_path"] = str(reference)
        print(f"Chatterbox voice conditioning enabled (private reference; language={language_id}).", flush=True)
    audio = model.generate(_chatterbox_spoken_text(text, language_id), **generation_options)
    torchaudio.save(str(path), audio.detach().cpu(), model.sr)
    return language_id


def _chatterbox_phrase_signature(sentence, language):
    """Stable cache key for one completed Chatterbox phrase and speaker reference."""
    language_id = _chatterbox_language_id(sentence, language)
    payload = {
        "schema": 4,
        "model": os.getenv("CHATTERBOX_CACHE_MODEL_TAG", "multilingual-v3"),
        "reference_voice": chatterbox_reference_fingerprint(),
        "cfg_weight": os.getenv("CHATTERBOX_CFG_WEIGHT", "0.3"),
        "language": language_id,
        "text": _chatterbox_spoken_text(str(sentence), language_id),
    }
    delivery = _chatterbox_delivery_options(str(sentence))
    if delivery:
        payload["delivery"] = delivery
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _chatterbox_cached_phrase(audio_path, metadata_path, signature):
    """Return the duration only for content-hashed, matching cached phrase audio.

    Old size-only records cannot prove their bytes and are regenerated rather
    than silently promoted to verified cache entries.
    """
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or metadata.get("schema") != 2 or metadata.get("signature") != signature:
            return None
        if not audio_path.is_file() or audio_path.stat().st_size < 1024:
            return None
        if int(metadata.get("size_bytes") or -1) != audio_path.stat().st_size:
            return None
        if metadata.get("sha256") != _file_sha256(audio_path):
            return None
        duration = float(metadata.get("duration_seconds") or 0)
        return duration if math.isfinite(duration) and 0.2 <= duration <= 120.0 else None
    except (OSError, ValueError, TypeError):
        return None


def _synth_all_chatterbox(sentences, language, build_dir):
    """Synthesize with per-phrase atomic caching and visible progress.

    A documentary can take hours on a CPU-only runner. Persisting each completed
    phrase means an interrupted/retried Actions run does not repeat hours of TTS.
    The cache key includes the exact text, language and model tag; partial WAVs
    are never treated as completed audio.
    """
    cache_setting = os.getenv("CHATTERBOX_CACHE_DIR", "").strip()
    cache_dir = Path(cache_setting) if cache_setting else Path(build_dir) / "chatterbox_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    global _LAST_CHATTERBOX_LANGUAGES
    _LAST_CHATTERBOX_LANGUAGES = []
    wavs = []
    reused = 0
    total = len(sentences)
    try:
        heartbeat_seconds = max(10.0, float(os.getenv("CHATTERBOX_HEARTBEAT_SECONDS", "60") or 60))
    except ValueError:
        heartbeat_seconds = 60.0

    for i, sentence in enumerate(sentences, start=1):
        phrase_language = _chatterbox_language_id(sentence, language)
        _LAST_CHATTERBOX_LANGUAGES.append(phrase_language)
        signature = _chatterbox_phrase_signature(sentence, language)
        wav = cache_dir / f"{signature}.wav"
        metadata_path = cache_dir / f"{signature}.json"
        cached_duration = _chatterbox_cached_phrase(wav, metadata_path, signature)
        if cached_duration is not None:
            try:
                screen = _screen_narration_audio(wav, label=f"Cached narration phrase {i} of {total}",
                                                 characters=_spoken_characters(sentence))
                if abs(screen["decoded_seconds"] - cached_duration) > max(0.15, cached_duration * 0.01):
                    raise NarrationIncompleteError("Cached narration duration changed.")
            except NarrationIncompleteError:
                print(f"Chatterbox narration {i}/{total}: cached phrase failed screening; regenerating.",
                      flush=True)
            else:
                reused += 1
                print(
                    f"Chatterbox narration {i}/{total}: reused cached phrase "
                    f"({cached_duration:.1f}s; {reused}/{i} cached).",
                    flush=True,
                )
                wavs.append(wav)
                continue

        temporary = cache_dir / f".{signature}.{os.getpid()}.partial.wav"
        metadata_temporary = cache_dir / f".{signature}.{os.getpid()}.partial.json"
        temporary.unlink(missing_ok=True)
        metadata_temporary.unlink(missing_ok=True)
        started = time.monotonic()
        heartbeat_stop = threading.Event()

        def heartbeat():
            while not heartbeat_stop.wait(heartbeat_seconds):
                elapsed = time.monotonic() - started
                print(
                    f"Chatterbox narration {i}/{total}: still synthesizing "
                    f"({len(str(sentence))} characters; {elapsed / 60.0:.1f} min elapsed).",
                    flush=True,
                )

        heartbeat_thread = threading.Thread(target=heartbeat, daemon=True)
        print(
            f"Chatterbox narration {i}/{total}: starting phrase "
            f"({len(str(sentence))} characters).",
            flush=True,
        )
        heartbeat_thread.start()
        try:
            # A stochastic decoder can emit a tiny/corrupt clip. Recover the
            # same immutable phrase, voice and delivery before accepting any
            # cache entry. Never retry an unavailable provider or change text.
            for attempt in range(1, 4):
                temporary.unlink(missing_ok=True)
                _synth_chatterbox(sentence, language, temporary)
                try:
                    duration = _dur(temporary) if temporary.is_file() else 0.0
                    size_bytes = temporary.stat().st_size if temporary.is_file() else 0
                    if not math.isfinite(duration) or duration < 0.2 or duration > 120.0 or size_bytes < 1024:
                        raise NarrationIncompleteError(
                            f"Chatterbox phrase {i}/{total} produced invalid audio "
                            f"({duration:.2f}s, {size_bytes} bytes).")
                    screen = _screen_narration_audio(temporary, label=f"Chatterbox narration phrase {i} of {total}",
                                                     characters=_spoken_characters(sentence))
                    if abs(screen["decoded_seconds"] - duration) > max(0.15, duration * 0.01):
                        raise NarrationIncompleteError(f"Chatterbox narration phrase {i} has inconsistent duration.")
                    break
                except (NarrationIncompleteError, subprocess.CalledProcessError, ValueError) as exc:
                    temporary.unlink(missing_ok=True)
                    if attempt == 3:
                        raise
                    print(f"WARNING: Chatterbox narration {i}/{total}: {exc} "
                          f"Regenerating unchanged phrase ({attempt + 1}/3).", flush=True)
            digest = _file_sha256(temporary)
            os.replace(temporary, wav)
            metadata_temporary.write_text(
                json.dumps({
                    "schema": 2,
                    "signature": signature,
                    "duration_seconds": round(duration, 3),
                    "size_bytes": wav.stat().st_size,
                    "sha256": digest,
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(metadata_temporary, metadata_path)
        except Exception:
            temporary.unlink(missing_ok=True)
            metadata_temporary.unlink(missing_ok=True)
            raise
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=2.0)

        elapsed = time.monotonic() - started
        print(
            f"Chatterbox narration {i}/{total}: completed in {elapsed / 60.0:.1f} min "
            f"({duration:.1f}s audio; cache {reused}/{i}).",
            flush=True,
        )
        wavs.append(wav)

    print(
        f"Chatterbox narration complete: {total} phrases; "
        f"{reused} reused from cache; {total - reused} synthesized.",
        flush=True,
    )
    return wavs

# Alternatives when the configured Edge voice is unavailable. Every list holds one gender only:
# a male presenter must never be given a female voice (production build 43691314957 was), and
# the reverse. A build that cannot keep the requested gender falls through to the next
# narration provider or fails; it does not change the speaker silently.
_EDGE_FALLBACK_VOICES = {
    ("english", "male"): ["en-IN-PrabhatNeural", "en-US-GuyNeural", "en-GB-RyanNeural"],
    ("english", "female"): ["en-IN-NeerjaNeural", "en-US-AriaNeural", "en-GB-SoniaNeural"],
    ("other", "male"): ["hi-IN-MadhurNeural", "en-IN-PrabhatNeural"],
    ("other", "female"): ["hi-IN-SwaraNeural", "hi-IN-AnanyaNeural", "en-IN-NeerjaNeural"],
}


def _edge_voice_candidates(language, gender):
    """The configured voice first, then other Edge voices of the same gender."""
    preferred = pick_voice(language, gender)
    if language == "hinglish" and os.getenv("STUDIO_HINGLISH_EDGE_POLICY"):
        from src.narration_hindi_pronunciation import fixed_hinglish_voice
        if not fixed_hinglish_voice(preferred):
            raise ValueError("Invalid fixed Hinglish narrator configuration")
        return [preferred]
    if language == "hindi" and os.getenv("STUDIO_PRODUCTION_NARRATION") == "verified-v1":
        return [preferred]
    key = ("english" if language == "english" else "other", "female" if gender == "female" else "male")
    return list(dict.fromkeys([preferred, *_EDGE_FALLBACK_VOICES[key]]))


def _same_voice_passes():
    """How often one voice is tried before another is used: ``EDGE_TTS_VOICE_PASSES`` (4).

    With the default waits (20, 40 and 80 s) one voice rides out an outage of over two minutes.
    """
    try:
        return max(1, int(float(os.getenv("EDGE_TTS_VOICE_PASSES", "4") or 4)))
    except ValueError:
        return 4


def _voice_retry_wait(attempt):
    """Seconds to wait before trying the same voice again: ``EDGE_TTS_VOICE_RETRY_SECONDS`` (20), doubling."""
    try:
        base = max(0.0, float(os.getenv("EDGE_TTS_VOICE_RETRY_SECONDS", "20") or 20))
    except ValueError:
        base = 20.0
    return base * (2 ** max(0, attempt - 1))


def _synth_all_edge(sentences, language, gender, build_dir):
    """Synthesize the complete narration with one voice; never mix voices mid-video.

    A phrase that fails is tried again with the same voice after a wait, keeping the phrases
    already spoken, before any other voice is considered: a short service outage must not
    change the speaker.
    """
    import time
    global _LAST_EDGE_VOICE, _LAST_EDGE_FAILURES
    _LAST_EDGE_VOICE = None
    _LAST_EDGE_FAILURES = []
    _edge_module()  # fail once, immediately, instead of once per voice and retry
    last_error = None
    passes = _same_voice_passes()
    for voice in _edge_voice_candidates(language, gender):
        wavs = []
        failed_index = None
        # Each successful phrase earns the next one its own bounded budget.
        # Outages on separate phrases must not exhaust a whole documentary.
        attempt = 1
        while attempt <= passes:
            try:
                for i in range(len(wavs), len(sentences)):
                    if i != failed_index:
                        attempt = 1
                    sentence = sentences[i]
                    if i == failed_index and attempt == passes and passes > 1:
                        # Last try with this voice: the same words without symbols, in case the
                        # service refuses a character rather than being unavailable.
                        plain = _plain_speech_text(sentence)
                        if plain and plain != sentence:
                            print(f"Edge voice {voice}: phrase {i + 1} is sent again as plain text.")
                            sentence = plain
                    mp3 = build_dir / f"s{i}.mp3"
                    wav = build_dir / f"s{i}.wav"
                    mp3.unlink(missing_ok=True)
                    wav.unlink(missing_ok=True)
                    rate, pitch = _prosody(i, len(sentences), sentences[i])
                    from core import edge_checkpoint
                    key = edge_checkpoint.location(language, voice, sentence, rate, pitch)
                    # A dropped websocket may interrupt the batch before lexical QA.
                    # Pending candidates stay local and cannot enter the shared cache.
                    pending = build_dir / ".pending-edge" / key.name if key else None
                    if edge_checkpoint.restore(key, wav) or edge_checkpoint.restore(pending, wav):
                        try:
                            _screen_narration_audio(wav, label=f"Recovered Edge phrase {i + 1}",
                                                    characters=_spoken_characters(sentence))
                        except NarrationIncompleteError:
                            wav.unlink(missing_ok=True)
                        else:
                            print(f"Recovered Edge phrase {i + 1}/{len(sentences)} for fresh verification.")
                            wavs.append(wav)
                            continue
                    asyncio.run(_synth_edge(sentence, voice, rate, pitch, mp3))
                    _to_wav(mp3, wav)
                    if not wav.exists() or wav.stat().st_size == 0:
                        raise RuntimeError(f"Edge TTS produced an empty WAV for chunk {i + 1}.")
                    if pending:
                        edge_checkpoint.save(pending, wav, _file_sha256(wav))
                    wavs.append(wav)
                if os.getenv("STUDIO_STRICT_NARRATION_QA") == "1":
                    import shutil
                    shutil.rmtree(build_dir / ".pending-edge", ignore_errors=True)
                print(f"Edge TTS narration completed with voice {voice}.")
                _LAST_EDGE_VOICE = voice
                return wavs
            except VoiceProviderUnavailable:
                raise
            except Exception as exc:
                last_error = exc
                failed_index = len(wavs)
                if attempt < passes:
                    wait = _voice_retry_wait(attempt)
                    print(f"WARNING: Edge voice {voice} failed at phrase {len(wavs) + 1} of {len(sentences)} "
                          f"({exc}); trying the same voice again in {wait:.0f} s.")
                    time.sleep(wait)
                attempt += 1
        # Which phrase stopped which voice, and why: without this a failed build cannot be
        # told apart from an outage (production build 43702915253 named the last voice only).
        stopped = min(len(wavs), len(sentences) - 1)
        excerpt = " ".join(str(sentences[stopped]).split())[:32]
        _LAST_EDGE_FAILURES.append(
            f"{voice} stopped at phrase {stopped + 1}/{len(sentences)} \"{excerpt}\" "
            f"({_short_error(last_error)})")
        print(f"WARNING: Edge voice {voice} failed {passes} times; trying another voice "
              f"of the same gender: {last_error}")
        for i in range(len(sentences)):
            (build_dir / f"s{i}.mp3").unlink(missing_ok=True)
            (build_dir / f"s{i}.wav").unlink(missing_ok=True)
    raise RuntimeError("All Edge TTS voices failed: " + "; ".join(_LAST_EDGE_FAILURES)) from last_error


def _synth_all_espeak(sentences, language, build_dir):
    """Offline last-resort narration; requires espeak-ng installed by CI."""
    import shutil
    if shutil.which("espeak-ng") is None:
        raise VoiceProviderUnavailable(
            "No narration provider is available: the offline fallback espeak-ng is not "
            "installed. Install edge-tts (pip install edge-tts) for the primary provider, "
            "or espeak-ng (apt-get install espeak-ng) for the offline fallback.")
    voice = "en" if language in {"english", "hinglish"} else "hi"
    wavs = []
    for i, sentence in enumerate(sentences):
        wav = build_dir / f"s{i}.wav"
        wav.unlink(missing_ok=True)
        subprocess.run(
            ["espeak-ng", "-v", voice, "-s", os.getenv("ESPEAK_RATE", "155"), "-a", "175", "-w", str(wav), sentence],
            check=True, capture_output=True, text=True,
         timeout=tool_timeout())
        if not wav.exists() or wav.stat().st_size < 128:
            raise RuntimeError(f"espeak-ng produced empty audio for chunk {i + 1}.")
        wavs.append(wav)
    print(f"Offline espeak-ng fallback completed using voice {voice}.")
    return wavs

def _nvidia_magpie_voice(language, gender):
    import requests
    override = os.getenv("NVIDIA_TTS_VOICE", "").strip()
    if override:
        return override
    api_key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not api_key:
        raise VoiceProviderUnavailable("NVIDIA Magpie requires NVIDIA_API_KEY.")
    endpoint = "https://877104f7-e885-42b9-8de8-f6e4c6303969.invocation.api.nvcf.nvidia.com"
    response = requests.get(endpoint + "/v1/audio/list_voices",
                            headers={"Authorization": f"Bearer {api_key}"},
                            timeout=(15, 45))
    response.raise_for_status()
    payload = response.json()
    locale = "HI-IN" if language in {"hindi", "hinglish"} else "EN-US"
    voices = []
    def collect(value):
        if isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            voices.extend(str(item) for item in value if isinstance(item, str))
    collect(payload)
    candidates = [voice for voice in voices if "Magpie-Multilingual." + locale in voice]
    if not candidates:
        raise RuntimeError(f"NVIDIA Magpie has no {locale} voices in its available voice list.")
    gender_terms = ("female", "woman", "aria", "mia", "isabela", "sofia", "louise") if gender == "female" else ("male", "man", "jason", "diego", "leo", "pascal", "ray", "siwei", "long", "houzhen")
    matching = [voice for voice in candidates if any(term in voice.lower() for term in gender_terms)]
    return (matching or candidates)[0]


def _synth_all_magpie(sentences, language, gender, build_dir):
    import requests
    """Synthesize a complete narration using NVIDIA's hosted Magpie HTTP endpoint."""
    api_key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not api_key:
        raise VoiceProviderUnavailable("NVIDIA Magpie requires NVIDIA_API_KEY.")
    endpoint = "https://877104f7-e885-42b9-8de8-f6e4c6303969.invocation.api.nvcf.nvidia.com"
    voice_name = _nvidia_magpie_voice(language, gender)
    language_code = "hi-IN" if language in {"hindi", "hinglish"} else "en-US"
    wavs = []
    for index, sentence in enumerate(sentences):
        response = requests.post(
            endpoint + "/v1/audio/synthesize",
            headers={"Authorization": f"Bearer {api_key}"},
            files={key: (None, value) for key, value in {
                "text": str(sentence), "language": language_code, "voice": voice_name,
                "encoding": "LINEAR_PCM", "sample_rate_hz": "22050",
            }.items()},
            timeout=(20, 180),
        )
        if response.status_code != 200:
            raise RuntimeError(f"NVIDIA Magpie HTTP {response.status_code}: {' '.join(response.text.split())[:200]}")
        wav = Path(build_dir) / f"s{index}.wav"
        temporary = wav.with_suffix(".nvidia-tmp.wav")
        temporary.write_bytes(response.content)
        if len(response.content) < 1024 or response.content[:4] != b"RIFF":
            temporary.unlink(missing_ok=True)
            raise RuntimeError("NVIDIA Magpie returned an invalid WAV response.")
        os.replace(temporary, wav)
        wavs.append(wav)
    print(f"NVIDIA Magpie narration completed with voice {voice_name}.")
    return wavs, voice_name


def _playback_speed(engine):
    """Return a bounded playback tempo; lower values slow Chatterbox narration."""
    if engine != "chatterbox":
        return 1.0
    try:
        configured = float(os.getenv("CHATTERBOX_PLAYBACK_SPEED", "1.04") or 1.04)
    except (TypeError, ValueError):
        configured = 1.04
    return max(0.85, min(configured, 1.10))


def narration_playback_speed(engine=None):
    """Public, bounded tempo applied to the configured engine's narration.

    Script sizing needs this value: a slower playback tempo produces fewer words a
    minute, so a script sized without it runs long. See ``longform_target_wpm`` in
    ``core/script_engine.py``.
    """
    selected = str(engine or os.getenv("TTS_ENGINE", "chatterbox")).strip().lower()
    return _playback_speed(selected or "chatterbox")


def synthesise(text, build_dir, language="hindi", gender="male", *, sentence_chunks=False, breaks=None, news_scenes=None):
    """Speak ``text`` and return ``(voice.wav, [(start, end, phrase), ...])``.

    ``breaks`` adds the silences the script asks for: ``{words spoken before it: seconds}``.
    """
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    # Controlled Hindi and Hinglish neural TTS policy: synthesize and independently
    # verify each full sentence rather than rejoining before recognition.
    # No text or pronunciation change and other callers retain the default.
    authored = None
    if news_scenes is not None:
        from core.news_short_evidence import NEWS_SCENE_GAP
        if sentence_chunks or breaks or not news_scenes or " ".join(news_scenes) != text:
            raise ValueError("News scene text differs from the requested bulletin")
        original_chunks, authored = [], []
        for scene in news_scenes:
            chunks = _speech_chunks(scene, language=language)
            if not chunks or " ".join(chunks).split() != scene.split():
                raise ValueError("News chunking changed approved words")
            original_chunks.extend(chunks)
            authored.extend([0.0] * (len(chunks)-1) + [NEWS_SCENE_GAP])
    elif sentence_chunks:
        if breaks:
            raise ValueError("Sentence-boundary narration does not support authored pauses")
        from src.narration_hindi_pronunciation import fixed_hinglish_voice
        provider = os.getenv("TTS_ENGINE", "").strip().lower()
        if not ((language == "hindi" and provider in {"edge", "chatterbox"})
                or (language == "hinglish" and provider == "edge"
                    and fixed_hinglish_voice(pick_voice(language, gender)))):
            raise ValueError("Sentence-boundary narration requires explicit Hindi or fixed Hinglish neural TTS")
        original_chunks = _sentences(text)
        if language == "hinglish":
            from src.narration_hindi_pronunciation import hinglish_phrases
            original_chunks = hinglish_phrases(original_chunks)
        elif provider == "edge" and os.getenv("STUDIO_HINDI_TTS_PRONUNCIATION_POLICY"):
            from src.narration_hindi_pronunciation import conditional_phrases
            original_chunks = conditional_phrases(original_chunks)
        if " ".join(original_chunks) != " ".join(str(text).split()):
            raise ValueError("Sentence segmentation did not preserve the full script")
    else:
        paced = _paced_chunks(text, language=language, breaks=breaks)
        original_chunks, authored = [chunk for chunk, _ in paced], [pause for _, pause in paced]
    pronunciation_map = shipped_pronunciation_map(language)
    sentences = [_apply_pronunciation_map(chunk, pronunciation_map) for chunk in original_chunks]
    # Record which authored forms were substituted, so the pronunciation report shows
    # what the voice was actually asked to say instead of only what was configured.
    from src.pronunciation_lexicon import applied_entries as _applied_entries, summary as _lexicon_summary
    pronunciation_applied = {}
    if pronunciation_map:
        for chunk in original_chunks:
            for hit in _applied_entries(chunk, pronunciation_map):
                pronunciation_applied[hit["written"]] = hit["spoken"]
    if not sentences:
        raise ValueError("No narration text was provided.")
    # Pause after the phrase that was just spoken (not the next phrase).
    pauses = [_pause_after(chunk) for chunk in sentences[:-1]] + [0.0]
    if authored:
        # A silence written into the script replaces the shorter punctuation pause.
        pauses = [(extra if news_scenes is not None and extra else max(pause, extra))
                  for pause, extra in zip(pauses[:-1], authored)] + [0.0]

    global _LAST_EDGE_FAILURES, _LAST_CHATTERBOX_LANGUAGES
    _LAST_EDGE_FAILURES = []
    _LAST_CHATTERBOX_LANGUAGES = []
    requested_engine = os.getenv("TTS_ENGINE", "chatterbox").strip().lower()
    if os.getenv("NVIDIA_TTS_ENABLED", "").strip().lower() in {"1", "true", "yes"}:
        selected_tts_model = os.getenv("NVIDIA_TTS_MODEL", "magpie-tts-multilingual").strip()
        if selected_tts_model != "magpie-tts-multilingual":
            raise VoiceProviderUnavailable(f"Unsupported NVIDIA_TTS_MODEL: {selected_tts_model}")
        requested_engine = "nvidia_magpie"
    required = os.getenv("TTS_REQUIRE_ENGINE", "").strip().lower()
    if "kokoro" in {required, requested_engine} and required and required != requested_engine:
        raise VoiceProviderUnavailable(f"Required engine {required} conflicts with {requested_engine}")
    engine = requested_engine
    fallback_reason = None
    require_requested_engine = (os.getenv("TTS_REQUIRE_ENGINE", "").strip().lower() == requested_engine
                               or requested_engine == "chatterbox")
    is_ci = os.getenv("CI", "").strip().lower() == "true" or os.getenv("GITHUB_ACTIONS", "").strip().lower() == "true"
    allow_chatterbox_ci = os.getenv("ALLOW_CHATTERBOX_ON_CI", "").strip().lower() == "true"
    if engine == "chatterbox" and is_ci and not allow_chatterbox_ci:
        raise VoiceProviderUnavailable(
            "Chatterbox is the required narration engine, but CI inference was not explicitly enabled; "
            "refusing to switch to Edge TTS. Set ALLOW_CHATTERBOX_ON_CI=true in the workflow.")
    if require_requested_engine and engine != requested_engine:
        raise VoiceProviderUnavailable(
            f"Required narration engine '{requested_engine}' is not enabled in this environment; refusing fallback.")

    # Provider cascade: requested engine -> multiple Edge voices -> offline espeak-ng.
    # A transient network outage must not abort a documentary after script generation.
    magpie_voice = None
    if engine == "kokoro":
        from core.kokoro_local import review_identity, speak
        try:
            identity = review_identity(language, gender)
            wavs, kokoro_voice = speak(sentences, language, gender, build_dir, _to_wav)
        except Exception as exc:
            raise VoiceProviderUnavailable(f"Local Kokoro synthesis failed: {exc}") from exc
    elif engine == "nvidia_magpie":
        try:
            wavs, magpie_voice = _synth_all_magpie(sentences, language, gender, build_dir)
        except Exception as magpie_exc:
            fallback_reason = f"NVIDIA Magpie failed ({type(magpie_exc).__name__}: {magpie_exc}); trying Edge TTS."
            if require_requested_engine:
                raise VoiceProviderUnavailable(f"Required narration engine NVIDIA Magpie failed: {magpie_exc}") from magpie_exc
            print("WARNING: " + fallback_reason)
            try:
                wavs = _synth_all_edge(sentences, language, gender, build_dir)
                engine = "edge"
            except Exception as edge_exc:
                fallback_reason += f" Edge TTS also failed ({type(edge_exc).__name__}: {edge_exc}); using offline espeak-ng."
                wavs = _synth_all_espeak(sentences, language, build_dir)
                engine = "espeak-ng"
    elif engine == "chatterbox":
        try:
            wavs = _synth_all_chatterbox(sentences, language, build_dir)
        except Exception as exc:
            fallback_reason = f"Chatterbox failed ({type(exc).__name__}: {exc}); trying Edge TTS."
            if require_requested_engine:
                raise VoiceProviderUnavailable(
                    f"Required narration engine 'chatterbox' failed; refusing provider fallback: {exc}") from exc
            print("WARNING: " + fallback_reason)
            for i in range(len(sentences)):
                (build_dir / f"s{i}.wav").unlink(missing_ok=True)
            try:
                wavs = _synth_all_edge(sentences, language, gender, build_dir)
                engine = "edge"
            except Exception as edge_exc:
                fallback_reason += f" Edge TTS also failed ({type(edge_exc).__name__}: {edge_exc}); using offline espeak-ng."
                print("WARNING: " + fallback_reason)
                wavs = _synth_all_espeak(sentences, language, build_dir)
                engine = "espeak-ng"
    else:
        try:
            wavs = _synth_all_edge(sentences, language, gender, build_dir)
            engine = "edge"
        except Exception as edge_exc:
            if require_requested_engine:
                if _transport_failure(edge_exc):
                    raise VoiceTransportError("Edge disconnected during synthesis. Resume the same voice.") from edge_exc
                raise VoiceProviderUnavailable("The required Edge narration engine failed.") from edge_exc
            if str(edge_exc).startswith("All Edge TTS voices failed"):
                fallback_reason = f"{edge_exc}; using offline espeak-ng."
            else:
                fallback_reason = (f"All Edge TTS voices failed ({type(edge_exc).__name__}: {edge_exc}); "
                                   "using offline espeak-ng.")
            print("WARNING: " + fallback_reason)
            wavs = _synth_all_espeak(sentences, language, build_dir)
            engine = "espeak-ng"

    # Every GitHub Actions production pipeline must use neural narration. Offline
    # espeak-ng is useful for local diagnostics, but its robotic delivery is not
    # acceptable in a published Short or documentary. A workflow may explicitly
    # opt out only for a non-release diagnostic job with TTS_REJECT_ROBOTIC_FALLBACK=0.
    reject_robotic = os.getenv("TTS_REJECT_ROBOTIC_FALLBACK", "").strip().lower()
    reject_robotic = reject_robotic in {"1", "true", "yes"} or (
        not reject_robotic and is_ci
    )
    if engine == "espeak-ng" and reject_robotic:
        raise VoiceProviderUnavailable(
            "Production narration refused: neural TTS was unavailable and the offline robotic voice is disabled. "
            "Restore a neural provider (Chatterbox, NVIDIA Magpie, or Edge TTS) before rendering.")

    if not isinstance(wavs, (list, tuple)) or len(wavs) != len(sentences):
        raise NarrationIncompleteError(
            "Narration did not return exactly one audio phrase for every text phrase.")
    gate = None
    if os.getenv("STUDIO_STRICT_NARRATION_QA", "").strip() == "1":
        from src.narration_production_gate import NarrationGate
        gate = NarrationGate(build_dir, language, engine)
        wavs = gate.repair_phrases(wavs, sentences)
    # Validate decoded signal in every phrase before it can be mixed with music.
    # Header duration alone can be valid for silence or a truncated provider reply.
    phrase_screens = [
        _screen_narration_audio(wav, label=f"Narration phrase {index + 1} of {len(sentences)}",
                                characters=_spoken_characters(sentences[index]))
        for index, wav in enumerate(wavs)
    ]
    # Chatterbox has no native rate argument in this integration. Apply a
    # subtle 4% tempo lift only to that engine; Edge already receives TTS_RATE.
    playback_speed = _playback_speed(engine)
    durations = [screen["decoded_seconds"] / playback_speed for screen in phrase_screens]
    completeness = check_narration_complete(sentences, durations)
    out = build_dir / "voice.wav"
    with tempfile.NamedTemporaryFile(dir=build_dir, prefix=".voice-", suffix=".wav", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        _join(wavs, pauses, temporary, speed=playback_speed,
              **({"scene_gaps": authored} if news_scenes is not None else {}))
        assembled = _screen_narration_audio(temporary, label="Assembled narration")
        expected_seconds = sum(durations) + sum(pauses)
        tolerance = max(0.35, expected_seconds * 0.01, len(wavs) * 0.04)
        if abs(assembled["decoded_seconds"] - expected_seconds) > tolerance:
            raise NarrationIncompleteError(
                "Assembled narration duration does not match its validated phrases; refusing to render.")
        if gate is not None:
            mastered = gate.finalize(temporary)
            # The gate verifies duration preservation; the existing timing
            # calculation below uses the repaired phrase durations.
            os.replace(mastered, temporary)
            assembled = _screen_narration_audio(temporary, label="Mastered narration")
        os.replace(temporary, out)
    finally:
        temporary.unlink(missing_ok=True)
    timings, current = [], 0.0
    for duration, pause, sentence in zip(durations, pauses, original_chunks):
        timings.append((current, current + duration, sentence))
        current += duration + pause
    # Chatterbox multilingual currently uses its checkpoint's default speaker in
    # this adapter; the gender argument does not select or clone a male/female voice.
    # Report that honestly instead of showing the unrelated legacy Edge voice name.
    reported_voice = (
        kokoro_voice if engine == "kokoro" else
        (_LAST_EDGE_VOICE or pick_voice(language, gender)) if engine == "edge"
        else (magpie_voice if engine == "nvidia_magpie"
              else ("Chatterbox multilingual default speaker" if engine == "chatterbox"
                    else "espeak-ng offline fallback"))
    )
    report = {
        "requested_engine": requested_engine,
        "actual_engine": engine,
        "fallback_reason": fallback_reason,
        "voice": reported_voice,
        "configured_voice": (pick_voice(language, gender) if engine == "edge" else reported_voice),
        "voice_identity_mode": "checkpoint_default_speaker" if engine == "chatterbox" else "provider_voice",
        "gender_request_applied": engine != "chatterbox",
        "delivery_profile": os.getenv("TTS_DELIVERY_PROFILE", "balanced"),
        "voice_gender_requested": gender,
        "voice_failures": list(_LAST_EDGE_FAILURES),
        "voice_changed": bool(engine == "edge" and _LAST_EDGE_VOICE
                              and _LAST_EDGE_VOICE != pick_voice(language, gender)),
        "providers_available": provider_status(),
        "language": language,
        "voice_licensing": _voice_licensing_record(engine, reported_voice),
        **({"kokoro_identity": identity} if engine == "kokoro" else {}),
        "delivery_intents": _delivery_intent_rows(original_chunks, language),
        "edge_first_pass_requests": [
            {"rate": rate, "pitch": pitch, "pause_seconds": pauses[i]}
            for i, sentence in enumerate(sentences)
            for rate, pitch in [_prosody(i, len(sentences), sentence)]
        ] if engine == "edge" else [],
        "pronunciation_map_entries": len(pronunciation_map),
        "pronunciation_applied": pronunciation_applied,
        "pronunciation_lexicon": (_lexicon_summary(str(language).strip().lower())
                                  if language and pronunciation_map else None),
        "pronunciation_lexicon_state": ("disabled" if os.getenv("PRONUNCIATION_LEXICON", "").strip().lower()
                                        in {"off", "0", "false", "none"} else "shipped"),
        "hindi_pronunciation_policy": os.getenv("STUDIO_HINDI_TTS_PRONUNCIATION_POLICY","").strip() if engine=="edge" and language in {"hindi","hinglish"} else None,
        "hinglish_edge_policy": os.getenv("STUDIO_HINGLISH_EDGE_POLICY") if engine=="edge" and language=="hinglish" else None,
        "chatterbox_phrase_languages": list(_LAST_CHATTERBOX_LANGUAGES),
        "chatterbox_pronunciation_version": CHATTERBOX_PRONUNCIATION_VERSION if engine == "chatterbox" else None,
        "hinglish_language_policy": (
            "Fixed Hindi Edge voice across both scripts." if language == "hinglish" and engine == "edge" else
            "Hindi-script phrases use the Hindi multilingual token; English-only phrases use English. "
            "Keep Hindi words in Devanagari and English terms in Latin script."
            if str(language).lower() == "hinglish" else None
        ),
        "gender": gender,
        "chunk_count": len(sentences),
        "characters": completeness["characters"],
        "words": completeness["words"],
        "characters_per_second": completeness["characters_per_second"],
        "speech_words_per_minute": completeness["words_per_minute"],
        "speech_seconds": round(sum(durations), 3),
        "inserted_pause_seconds": round(sum(pauses), 3),
        "authored_pauses": [{"after_phrase": index, "seconds": extra}
                            for index, extra in enumerate((authored or [])[:-1], start=1) if extra > 0],
        "assembled_duration_seconds": round(assembled["decoded_seconds"], 3),
        "audio_sha256": _file_sha256(out),
        "text_sha256": hashlib.sha256(str(text or "").encode("utf-8")).hexdigest(),
        "signal_screen": {
            "version": 1,
            "phrase_count": len(phrase_screens),
            "silence_threshold_dbfs": -55.0,
            "minimum_phrase_non_silent_seconds": round(
                min(screen["non_silent_seconds"] for screen in phrase_screens), 3),
            "assembled_non_silent_seconds": round(assembled["non_silent_seconds"], 3),
            "notice": "Signal screening does not recognise words or prove that audio is speech.",
        },
        "playback_speed": playback_speed,
        "target_delivery": os.getenv("TTS_DELIVERY_PROFILE", "balanced"),
        "speech_rate_metric_note": "Whitespace-token WPM is approximate for Hindi/Hinglish; use it as a trend, not a naturalness score.",
        "strict_narration_qa": gate.report if gate is not None else None,
        "human_voice_review": "pending",
        "notice": "Technical metadata does not certify naturalness, emotion, pronunciation or professional performance; listen to the complete narration.",
    }
    report_temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=build_dir,
                                         prefix=".narration-report-", suffix=".json", delete=False) as handle:
            report_temporary = Path(handle.name)
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(report_temporary, build_dir / "narration_synthesis_report.json")
    finally:
        if report_temporary is not None:
            report_temporary.unlink(missing_ok=True)
    return out, timings


from core.monitoring import monitored as _monitored
from core.ffmpeg_utils import PROBE_TIMEOUT, render_timeout, tool_timeout
_synthesise_raw = synthesise
synthesise = _monitored("tts", "synthesise", _synthesise_raw)
