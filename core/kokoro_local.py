"""Optional CPU-only review narration. No remote downloads or implicit fallback."""

import hashlib
import os
import re
import tempfile
import wave
from pathlib import Path


def inputs(language, gender):
    paths = [
        Path(os.environ.get(key, ""))
        for key in ("KOKORO_MODEL_PATH", "KOKORO_VOICES_PATH")
    ]
    if not all(p.is_file() for p in paths):
        raise ValueError(
            "Set KOKORO_MODEL_PATH and KOKORO_VOICES_PATH to local model and voice files"
        )
    if language not in ("english", "hindi", "hinglish"):
        raise ValueError("Unsupported Kokoro language")
    english = language == "english"
    male = gender == "male"
    speaker = (
        ("am_michael" if male else "af_heart")
        if english
        else ("hm_omega" if male else "hf_alpha")
    )
    return paths, speaker


def fingerprint(language, gender):
    paths, speaker = inputs(language, gender)
    hashes = []
    for path in paths:
        with path.open("rb") as stream:
            hashes.append(hashlib.file_digest(stream, "sha256").hexdigest())
    return [speaker, *hashes]


def parts(text, language):
    if language != "hinglish":
        return [(text, "en-us" if language == "english" else "hi")]
    # Preserve the same speaker, only switch phonemizers at script boundaries.
    groups = re.split(r"([A-Za-z]+(?:[ '\-]+[A-Za-z]+)*)", text)
    return [
        (chunk.strip(), "en-us" if i % 2 else "hi")
        for i, chunk in enumerate(groups)
        if re.search(r"\w", chunk)
    ]


def speak(sentences, language, gender, directory, convert):
    # Disable 1DS before the runtime initializes, including its startup event.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    import numpy as np
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    (model, voices), speaker = inputs(language, gender)
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, os.cpu_count() or 1)
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(model), sess_options=options, providers=["CPUExecutionProvider"]
    )
    engine = Kokoro.from_session(session, str(voices))
    files = []
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        raw = Path(scratch) / "speech.wav"
        for i, phrase in enumerate(sentences):
            with wave.open(str(raw), "wb") as stream:
                stream.setparams((1, 2, 24000, 0, "NONE", ""))
                for chunk, locale in parts(phrase, language):
                    samples, rate = engine.create(chunk, voice=speaker, lang=locale)
                    if (
                        rate != 24000
                        or not samples.size
                        or not np.isfinite(samples).all()
                    ):
                        raise ValueError(f"Invalid Kokoro audio in phrase {i + 1}")
                    stream.writeframes(
                        (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
                    )
            target = Path(directory) / f"s{i}.wav"
            convert(raw, target)
            files.append(target)
    return files, speaker


# Reviewed CPU render inputs. These identify the bytes, not publication rights.
MODEL_SHA256 = "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"
VOICES_SHA256 = "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"


def review_identity(language, gender):
    from importlib.metadata import version

    voice, model, bank = fingerprint(language, gender)
    return dict(version=version("kokoro-onnx"), voice=voice, model=model, bank=bank,
                scope="private_review")


def verified_review(report):
    """Require an explicit local request and complete identity, never fallback."""
    language = report.get("language")
    gender = report.get("voice_gender_requested")
    if language not in ("english", "hindi", "hinglish") or gender not in ("male", "female"):
        return False
    voice = {("english", "male"): "am_michael", ("english", "female"): "af_heart",
             ("hindi", "male"): "hm_omega", ("hindi", "female"): "hf_alpha",
             ("hinglish", "male"): "hm_omega", ("hinglish", "female"): "hf_alpha"}[language, gender]
    expected = dict(version="0.7.0", voice=voice, model=MODEL_SHA256,
                    bank=VOICES_SHA256, scope="private_review")
    return (report.get("requested_engine") == report.get("actual_engine") == "kokoro"
            and report.get("kokoro_identity") == expected
            and report.get("voice") == report.get("configured_voice") == voice
            and not report.get("fallback_reason") and not report.get("voice_changed")
            and (report.get("signal_screen") or {}).get("phrase_count") == report.get("chunk_count")
            and bool(report.get("chunk_count"))
            and (report.get("voice_licensing") or {}).get("blocking") is True)
