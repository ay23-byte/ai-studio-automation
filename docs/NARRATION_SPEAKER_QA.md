# PN-007 Long-form speaker consistency

Run on generated narration only (not music-mixed final video), with a
trusted local SpeechBrain ECAPA model and an authorized 6–30 second
reference clip of the intended narrator. Provision model and dependencies
separately. Supply the SHA-256 of the authorized reference, not a digest
computed from an arbitrary replacement clip.

Chapter manifest: ordered contiguous ranges in seconds, each at least six
seconds, covering the exact narration duration. Example:
```json
[{"chapter":"Opening","start":0,"end":60},{"chapter":"Main","start":60,"end":300}]
```

```bash
python -m src.narration_speaker_qa --audio voice.wav \
 --reference authorized-reference.wav --reference-sha256 EXPECTED_HASH \
 --chapters chapters.json --model /path/to/local/ecapa --report speaker-qa.json
```

The inspector compares all 6–12 second windows with a fixed reference and
their preceding window. Chapter summaries identify flagged segments and
minimum similarity. The initial cosine threshold of 0.75 is heuristic,
not calibrated for English, Hindi or Hinglish; MATCH is not proof of
identity. Silence and other missing evidence can require review. Signal
energy does not establish speech activity; mixed voices and very short
speaker changes may be missed. A real language- and model-specific
validation matrix is required before production gating.

The regression suite tests the 5/10/15/20/30-minute window plans using
injected fixtures, not live embeddings. No model downloads are requested,
no production voice or publishing changes are made, and no embedding
vectors are written to the report. Use trusted local model files only.
