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
| WhisperX | Optional forced alignment of voice_timings.json | Mock test only. Requires whisperx, STUDIO_WHISPERX_LANGUAGE (en or hi), STUDIO_WHISPERX_ALIGN_MODEL directory and whisperx in STUDIO_REVIEW_MODELS. Does not independently transcribe. |
| PaddleOCR | Optional frame OCR | Mock test only. Requires PaddleOCR 3 API, CPU PaddlePaddle, STUDIO_OCR_DET and STUDIO_OCR_REC model directories and ocr in STUDIO_REVIEW_MODELS. |

For either renderer, requested model errors propagate. Inspect local_model_review.json in the job directory and verify video_sha256 against the encoded MP4. The report remains REVIEW. No model changes the narration edit timeline. A separate review of the English 24.33 s Short found repetitive counters and 1.3 LU loudness range. The script was hand-authored. Daily News and documentary acceptance, visual renderer benchmarks, multilingual pronunciation, asset and voice clearance, and target laptop performance remain open.

Run the adapter tests with `python -m pytest tests/test_local_studio_models.py`. They exercise contracts without downloading weights.
