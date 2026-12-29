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
