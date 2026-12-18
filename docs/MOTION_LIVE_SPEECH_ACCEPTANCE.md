 # Live motion speech acceptance

Run from the repository root after installing the existing Remotion browser and Python dependencies, FFmpeg and Noto fonts. Use an Edge TTS release supporting the WordBoundary constructor option.

```bash
STUDIO_LIVE_TTS_ACCEPTANCE=1 STUDIO_REMOTION_ARTIFACT_DIR=artifacts/remotion python -m pytest tests/test_live_motion_speech_acceptance.py -q -rs
```

Use a fresh artifact directory on each run. The opt-in test makes live network calls using three fixed non-personal narration samples (English, Hindi and mixed-script Hinglish). It fails rather than substituting synthetic speech. It checks provider word events, audio fingerprint, full render/decode, stream duration drift and decoded speech-window energy coverage. This is not independent lexical alignment, pronunciation review or pixel-level word recognition. No publishing. The normal offline test suite skips live speech by design.
