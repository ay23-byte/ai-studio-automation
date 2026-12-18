# PN-009 opt-in production narration gate

Set these variables in a controlled, non-publishing run:
```env
STUDIO_STRICT_NARRATION_QA=1
STUDIO_LOCAL_WHISPER_MODEL=/local/whisper
STUDIO_LOCAL_SPEAKER_MODEL=/local/ecapa
STUDIO_SPEAKER_REFERENCE=/local/authorized-reference.wav
STUDIO_SPEAKER_REFERENCE_SHA256=expected_digest
TTS_ENGINE=chatterbox
TTS_PROSODY_PROFILE=documentary
```

The existing core.voice.synthesise path now inspects and repairs phrases
before decoding and calculating durations. Repaired phrase timings are
returned through the existing API. The assembled narration is inspected
for speaker drift and mastered without music; only a passing, duration-
preserving candidate is returned. The renderer's existing music mixing
is unchanged. Reports are retained in a per-run narration-qa directory.
An unresolved QA result raises before returning narration to the caller.

This is opt-in: no production schedules or release policies were changed.
Only Chatterbox is supported. Existing provider selection and pronunciation
rules are preserved. The voice API has no chapter map, so speaker analysis
covers the whole programme as one range. Chapter-level gates and direct
word-level animation/subtitle regeneration must be validated separately.
The existing downstream callers receive updated phrase timings, not a
new forced-alignment guarantee. No live inference or end-to-end production
acceptance has been established by the fixture tests. Human listening and
phonetic accuracy verification remain required.
