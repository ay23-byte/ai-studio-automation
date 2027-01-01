# Live independent synchronization QA acceptance

This opt-in acceptance suite exercises actual speech generation, rendering,
independent speech recognition, OCR, bounded visual repair, and accepted
candidate integrity for English, Hindi and mixed-script Hinglish. No release
or publishing action is involved.

Prerequisites: existing Python and Remotion dependencies, local FFmpeg/FFprobe,
Noto fonts, Tesseract with eng and hin language packs, faster-whisper and an
already provisioned multilingual CTranslate2 Whisper model. The suite will
not download a model or silently substitute synthetic narration.

Run in a fresh artifact directory:

```bash
STUDIO_LIVE_SYNC_QA_ACCEPTANCE=1 \
STUDIO_REMOTION_ARTIFACT_DIR=artifacts/live-qa-trial-01 \
STUDIO_LOCAL_WHISPER_MODEL=/path/to/local/model \
python -m pytest tests/test_live_motion_sync_qa_acceptance.py -q -rs
```

The aggregate acceptance.json retains each language outcome, even if another
language fails. REVIEW or an error fails the test. A PASS is scoped to speech
and sampled visible word presence, not active-word highlight onset,
human-like pronunciation, complete production readiness or publishing.
Existing offline CI skips this network-dependent matrix. Actual live results
must be collected separately; a merged PR is not evidence of live success.
