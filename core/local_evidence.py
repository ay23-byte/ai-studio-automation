"""Optional CPU evidence for review. Never substitutes for a production gate."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin


def rank_packet(packet, topic):
    """Rerank only retrieved passages within their original publisher records."""
    path = os.getenv("STUDIO_SENTENCE_MODEL")
    if not path or not topic or not packet:
        return packet
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(path, device="cpu", local_files_only=True)
    query = model.encode(topic, normalize_embeddings=True)
    for row in packet:
        snippets = row["passages"]
        scores = model.encode(snippets, normalize_embeddings=True) @ query
        row["passages"] = [
            snippets[i]
            for i in sorted(range(len(snippets)), key=lambda i: -float(scores[i]))
        ]
    return packet


def _speech(wav, root, enabled):
    import wave

    import numpy as np
    import torch

    torch.set_num_threads(min(4, os.cpu_count() or 1))
    with wave.open(str(wav), "rb") as f:
        audio = (
            np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype("float32")
            / 32768
        )
    result = {}
    if "silero" in enabled:
        from silero_vad import get_speech_timestamps, load_silero_vad

        model = load_silero_vad(onnx=True)
        spans = get_speech_timestamps(
            torch.from_numpy(audio), model, sampling_rate=16000
        )
        result["speech_intervals"] = [
            {k: float(v) / 16000 for k, v in span.items()} for span in spans
        ]
        if not spans:
            raise ValueError("Silero detected no speech")
    if "whisperx" in enabled:
        import whisperx

        model_path = Path(os.environ["STUDIO_WHISPERX_ALIGN_MODEL"])
        if not model_path.is_dir():
            raise ValueError("Provide an installed local alignment model directory")
        language = os.environ["STUDIO_WHISPERX_LANGUAGE"]
        if language not in {"en", "hi"}:
            raise ValueError("Choose a validated English or Hindi alignment model")
        model, meta = whisperx.load_align_model(
            language_code=language, device="cpu", model_name=str(model_path)
        )
        timings = json.loads((root / "voice_timings.json").read_text(encoding="utf-8"))
        segments = [
            {"start": start, "end": end, "text": text} for start, end, text in timings
        ]
        words = whisperx.align(segments, model, meta, audio, "cpu")["word_segments"]
        if not words or any("start" not in word or "end" not in word for word in words):
            raise ValueError("Incomplete WhisperX word alignment")
        previous = 0.0
        for word in words:
            start, end = float(word["start"]), float(word["end"])
            if not previous <= start < end <= len(audio) / 16000 + 0.001:
                raise ValueError("Invalid WhisperX timestamps for decoded audio")
            previous = start
        result["forced_alignment"] = words
    return result


def _frames(video, samples, scratch, enabled):
    from PIL import Image

    if "clip" in enabled:
        import open_clip
        import torch

        torch.set_num_threads(min(4, os.cpu_count() or 1))
        weights = Path(os.environ["STUDIO_CLIP_WEIGHTS"])
        if not weights.is_file():
            raise ValueError("OpenCLIP requires local weights")
        model, _, preprocess = open_clip.create_model_and_transforms(
            "ViT-B-32", pretrained=str(weights), device="cpu"
        )
        model.eval()
        tokenizer = open_clip.get_tokenizer("ViT-B-32")
    if "ocr" in enabled:
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        from paddleocr import PaddleOCR

        paths = [Path(os.environ[key]) for key in ("STUDIO_OCR_DET", "STUDIO_OCR_REC")]
        if not all(p.is_dir() for p in paths):
            raise ValueError(
                "PaddleOCR requires local detection and recognition directories"
            )
        ocr = PaddleOCR(
            text_detection_model_name=os.getenv("STUDIO_OCR_DET_NAME"),
            text_recognition_model_name=os.getenv("STUDIO_OCR_REC_NAME"),
            cpu_threads=min(4, os.cpu_count() or 1),
            enable_mkldnn=False,
            device="cpu",
            text_detection_model_dir=str(paths[0]),
            text_recognition_model_dir=str(paths[1]),
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )
    rows = []
    frame = scratch / "frame.png"
    for index, (start, duration, text) in enumerate(samples):
        t = float(start) + float(duration) / 2
        subprocess.run(
            [
                ffmpeg_bin(),
                "-v",
                "error",
                "-y",
                "-ss",
                str(t),
                "-i",
                str(video),
                "-frames:v",
                "1",
                str(frame),
            ],
            check=True,
            timeout=45,
        )
        row = {"scene": index + 1, "time": t}
        if "clip" in enabled:
            with Image.open(frame) as im, torch.inference_mode():
                x = model.encode_image(preprocess(im).unsqueeze(0))
                y = model.encode_text(tokenizer([text]))
                row["image_text_cosine"] = float(
                    torch.nn.functional.cosine_similarity(x, y).item()
                )
        if "ocr" in enabled:
            row["visible_text"] = [
                v for page in ocr.predict(str(frame)) for v in page["rec_texts"]
            ]
        rows.append(row)
        frame.unlink()
    if not rows:
        raise ValueError("No scenes to inspect")
    return rows


def transcribe_mix(video, root, *, language=None):
    """Unprompted ASR of the actual mix. A mismatch must remain visible."""
    from faster_whisper import WhisperModel
    import jiwer
    import unicodedata

    def normalize(text):
        return " ".join("".join(
            ch if unicodedata.category(ch)[0] in "LMN" else " "
            for ch in unicodedata.normalize("NFC", text.casefold())).split())

    model_path = Path(os.environ["STUDIO_ASR_MODEL"])
    if not (model_path/"model.bin").is_file():
        raise ValueError("A local Faster Whisper model is required")
    reference = json.loads((root/"voice_timings.json").read_text(encoding="utf8"))
    language = language or os.environ["STUDIO_ASR_LANGUAGE"]
    model = WhisperModel(str(model_path.resolve()), device="cpu", compute_type="int8",
                         cpu_threads=3, local_files_only=True)
    import numpy as np

    pcm = subprocess.check_output([ffmpeg_bin(), "-v", "error", "-xerror", "-i", str(video),
                                   "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                                  timeout=180)
    segments, _ = model.transcribe(np.frombuffer(pcm, dtype="<f4").copy(), word_timestamps=True,
                                   language={"english": "en", "hindi": "hi", "hinglish": None}[language],
                                   condition_on_previous_text=False)
    words = [{"start": w.start, "end": w.end, "text": w.word.strip()}
             for segment in segments for w in segment.words or []]
    expected = normalize(" ".join(row[2] for row in reference))
    heard = normalize(" ".join(row["text"] for row in words))
    if not expected or not heard:
        raise ValueError("Missing speech reference or no speech recognised")
    with (model_path/"model.bin").open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    review = dict(language=language, model_sha256=digest, words=words, expected=expected,
                heard=heard, wer=jiwer.wer(expected, heard), cer=jiwer.cer(expected, heard))
    if language == "hinglish":
        # Keep the independent full pass above. This extra diagnostic only
        # supplies the phrase language, never any prompt words, to the decoder.
        import re

        audio = np.frombuffer(pcm, dtype="<f4")
        phrases = []
        for start, end, text in reference:
            indic = bool(re.search(r"[\u0900-\u097f]", text))
            latin = bool(re.search("[a-zA-Z]", text))
            locale = None if indic == latin else ("hi" if indic else "en")
            if not 0 <= start < end <= len(audio)/16000:
                raise ValueError("Phrase falls outside the decoded mix")
            section = audio[round(start*16000):round(end*16000)].copy()
            spans, _ = model.transcribe(section, language=locale, condition_on_previous_text=False,
                                        beam_size=2, temperature=0)
            phrase = normalize(" ".join(span.text for span in spans))
            phrases.append(dict(start=start, end=end, language=locale, heard=phrase,
                                expected=normalize(text)))
        combined = " ".join(row["heard"] for row in phrases)
        review["language_routed"] = dict(phrases=phrases, wer=jiwer.wer(expected, combined),
                                         cer=jiwer.cer(expected, combined))
    return review


def inspect(video, build_dir, samples, *, captions=None):
    enabled = set(
        os.getenv("STUDIO_REVIEW_MODELS", "").lower().replace(" ", "").split(",")
    ) - {""}
    if not enabled:
        return
    root = Path(build_dir)
    path = root / "local_model_review.json"
    path.unlink(missing_ok=True)
    if enabled - {"silero", "whisperx", "clip", "ocr", "asr"}:
        raise ValueError("Unknown STUDIO_REVIEW_MODELS entry")
    with open(video, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    report = {
        "video_sha256": digest,
        "models": sorted(enabled),
        "status": "REVIEW",
        "certified": False,
    }
    with tempfile.TemporaryDirectory(dir=root) as temp:
        if "asr" in enabled:
            report["transcription"] = transcribe_mix(video, root)
            track = Path(captions) if captions is not None else root / "subs.ass"
            if track.is_file():
                from core.speech_cues import review
                report["caption_timing"] = review(track, report["transcription"]["words"])
        if enabled & {"silero", "whisperx"}:
            wav = Path(temp) / "audio.wav"
            subprocess.run(
                [
                    ffmpeg_bin(),
                    "-v",
                    "error",
                    "-i",
                    str(video),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    str(wav),
                ],
                check=True,
                timeout=180,
            )
            report.update(_speech(wav, root, enabled))
        if enabled & {"clip", "ocr"}:
            report["frames"] = _frames(video, samples, Path(temp), enabled)
    path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8",
    )
    return report
