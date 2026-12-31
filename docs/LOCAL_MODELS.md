# Optional local studio providers

These settings are for private review runs. The normal production profile, licensing checks and release criteria still apply. No workflow enables these models by default. Keep publishing disabled and use a clean environment without hosted provider keys, including any loaded from .env. Gemini stays primary when configured.

## Setup

Use Python 3.11 or 3.12 with FFmpeg and FFprobe on PATH. Start with the repository environment. Install only the providers needed in a dedicated review environment. The following groups describe the tested CPU packages. Use local licensed copies of all weights and voices.

```sh
python -m pip install kokoro-onnx==0.7.0 onnxruntime==1.32.0 trafilatura==2.4.0
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 torchvision==0.23.0 torchaudio==2.8.0
python -m pip install silero-vad==6.3 open-clip-torch==3.2.0 sentence-transformers==5.1.2 transformers==4.57.3
```

Each group of environment variables can be used independently. Substitute absolute paths. Start a loopback Ollama server with the selected model already installed. The client uses the existing fallback path and refuses to silently select another installed model.

```sh
export OLLAMA_BASE_URL=http://127.0.0.1:11434 OLLAMA_MODEL=qwen3:0.6b LLM_PROVIDER_ORDER=ollama
export STUDIO_ARTICLE_EXTRACTOR=trafilatura STUDIO_SENTENCE_MODEL=/models/all-MiniLM-L6-v2
export TTS_ENGINE=kokoro TTS_REQUIRE_ENGINE=kokoro
export KOKORO_MODEL_PATH=/models/kokoro-v1.0.onnx KOKORO_VOICES_PATH=/models/voices-v1.0.bin
export STUDIO_REVIEW_MODELS=silero,clip STUDIO_CLIP_WEIGHTS=/models/open_clip_model.safetensors
```

## Integration and evidence

| Component | Execution path | Evidence and limits |
| --- | --- | --- |
| Qwen3 0.6B Q8_0 | Ollama chat completions | Returned valid title and narration JSON for one English prompt. Full script fidelity remains unverified. |
| Trafilatura | Bounded documentary HTML response | Exercised with a local article fixture. Existing extraction handles short results. |
| Sentence Transformers | Documentary passages within each source | Ran MiniLM on an English example. Ranking never authorizes claims. Use language-appropriate weights for other languages. |
| Kokoro ONNX | Shared synthesis and checkpoint identity | Rendered English, Hindi and mixed Devanagari/English samples and an English Short. Romanized Hindi is ambiguous. No production voice approval. |
| Silero VAD | Decoded 16 kHz mono audio | Detected speech in all three WAVs and the Short. Cannot verify individual words. |
| OpenCLIP | One frame at each scene midpoint | ViT-B-32 LAION 2B weights evaluated three frames. Raw cosine scores have no calibrated approval threshold. |
| WhisperX | Optional forced alignment of voice_timings.json | Live English alignment on the News Short with WhisperX 3.7.4 and local wav2vec2-base-960h produced 85 timed words. Requires whisperx, STUDIO_WHISPERX_LANGUAGE (en or hi), STUDIO_WHISPERX_ALIGN_MODEL directory and whisperx in STUDIO_REVIEW_MODELS. Does not independently transcribe. |
| PaddleOCR | Optional frame OCR | PaddleOCR 3.3.2 and PaddlePaddle 3.2.2 read all five sampled News frames. Requires PaddleOCR 3 API, CPU PaddlePaddle, STUDIO_OCR_DET and STUDIO_OCR_REC model directories and ocr in STUDIO_REVIEW_MODELS. |

For either renderer, requested model errors propagate. Inspect local_model_review.json in the job directory and verify video_sha256 against the encoded MP4. The report remains REVIEW. No model changes the narration edit timeline. A separate review of the English 24.33 s Short found repetitive counters and 1.3 LU loudness range. The script was hand-authored. Daily News and documentary acceptance, multilingual pronunciation, asset and voice clearance, and target laptop performance remain open.

Run the adapter tests with `python -m pytest tests/test_local_studio_models.py`. They exercise contracts without downloading weights.

## Review an existing Short in isolated CPU environments

Use the job directory that produced the exact MP4. A report is bound to the SHA-256 of the supplied video. Each model writes a separate report under job_dir/model_reviews/model_name. Forced alignment fits the supplied script to speech. It cannot certify pronunciation. OCR samples the middle of each scene and can miss brief collisions.

```sh
export ORT_DISABLE_TELEMETRY=1 HF_HUB_OFFLINE=1
export STUDIO_WHISPERX_LANGUAGE=en STUDIO_WHISPERX_ALIGN_MODEL=/models/wav2vec2-base-960h
export NLTK_DATA=/models/nltk_data
python scripts/review_local_models.py output/shorts_3.mp4 build/job_3 --model whisperx

export STUDIO_OCR_DET=/models/PP-OCRv5_mobile_det_infer STUDIO_OCR_DET_NAME=PP-OCRv5_mobile_det
export STUDIO_OCR_REC=/models/en_PP-OCRv5_mobile_rec_infer STUDIO_OCR_REC_NAME=en_PP-OCRv5_mobile_rec
python scripts/review_local_models.py output/shorts_3.mp4 build/job_3 --model ocr
```

Use the Python interpreter of each model's environment. The English alignment run used CPU torch and torchaudio 2.8.0, transformers 4.57.3 and preinstalled NLTK punkt_tab data. The OCR model names must match Global.model_name inside their local inference.yml files. The English recognition model has no Hindi acceptance evidence. For animation configuration see [Browser motion](BROWSER_MOTION.md).

## Speech-timed edits on CPU

Set `STUDIO_ALIGN_SPEECH=1` and `STUDIO_ASR_MODEL` to an absolute directory
containing local Faster Whisper weights, vocabulary and tokenizer. The optional
runtime requires faster-whisper and jiwer. No download is requested. A missing
model or invalid clock fails the requested alignment. Leave the flag unset to
use the existing narration clock without the ASR pass.

All three editors can adjust shared boundaries of burned captions on the
original narration track. At least 80% of tokens must match in order. Only
adjacent matched words can move a boundary and neither caption can become
shorter than 160 ms. Low-confidence matches leave the original text and
timings intact. Sidecar translations remain phrase-timed. The build records
`speech_alignment.json` and `caption_refinement.json`.

For a documentary, each visual can specify a complete `narration_passage`
starting at its exact `narration_anchor`. Supply disjoint passages that
reconstruct the chapter in order. With at least 85% matched words and all
internal cue starts present, picture changes follow the narration while
respecting the presenter, title, minimum shot length and chapter end.
Evidence readability rules still apply. For lunar diagrams the optional
`lunar_view` values are `orbit`, `sequence`, `light` and `rotation`.
The phase range is a fraction of the cycle starting at new moon.

Run `python scripts/review_local_models.py VIDEO JOB_DIR --model asr`
after encoding. The final-mix review compares ordered words to ASS intervals,
reports unmatched coverage and lists speech midpoints over 250 ms outside
their captions. This uses a separate recognition pass on the mix. The same
model can share errors with the alignment pass. Inspect the video and listen
before any public release. These diagnostics grant no release approval.
