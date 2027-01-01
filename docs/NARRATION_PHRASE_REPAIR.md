# PN-006 bounded phrase regeneration

This review-only CLI expects the same ordered phrase manifest as PN-005.
Inputs must be original Chatterbox phrase WAVs and the exact wording supplied
to the original synthesis adapter. Use the same model tag, reference voice,
language, configuration and delivery profile as the original generation.
The runner checks that the configured synthesis identity does not change
during repair; it cannot prove historical speaker identity of supplied WAVs.

```bash
python -m src.narration_phrase_repair --manifest phrases.json \
  --model /path/to/local/whisper --language hinglish \
  --output fresh-repair-directory --max-attempts 2
```

Original files are never overwritten. Matching phrases are copied unchanged.
Only lexical mismatches trigger regeneration; every regenerated candidate is
inspected again. Maximum three regeneration attempts per phrase. All phrases
must pass before an accepted manifest is emitted. Unresolved batches retain
repair_report.json but no accepted directory. Model or evidence errors fail
closed. This is not yet invoked by core.voice.synthesise or the scheduled
production pipelines; final assembly, timing recalculation and independent
speaker verification remain separate. ASR agreement is not phonetic proof.
Offline tests use injected fixtures; live model inference remains unverified.
