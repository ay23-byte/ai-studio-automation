#!/usr/bin/env bash
set -euo pipefail
# Match the real duration matrix. The Qwen and Chatterbox transformers
# versions are incompatible in the same interpreter.
echo "STUDIO_ANIMATION_PYTHON=$RUNNER_TEMP/studio-animation/bin/python" >> "${GITHUB_ENV:?}"
python -m pip install --no-cache-dir --retries 5 --timeout 120 -r requirements-ci.txt chatterbox-tts==0.1.7 \
  faster-whisper==1.2.1 ctranslate2==4.9.4 transformers==5.2.0 \
  speechbrain==1.1.1 huggingface-hub==1.33.0
python -m pip check
if [[ "${STUDIO_SMOKE_LANGUAGE:-}" == english ]]; then exit 0; fi
decoder="${RUNNER_TEMP:?}/studio-qwen"
python -m venv "$decoder"
"$decoder/bin/python" -m pip install --index-url https://download.pytorch.org/whl/cpu \
  torch==2.6.0 torchaudio==2.6.0 torchvision==0.21.0
"$decoder/bin/python" -m pip install qwen-asr==0.0.6 transformers==4.57.6
"$decoder/bin/python" -m pip check
echo "STUDIO_QWEN_ASR_PYTHON=$decoder/bin/python" >> "${GITHUB_ENV:?}"
