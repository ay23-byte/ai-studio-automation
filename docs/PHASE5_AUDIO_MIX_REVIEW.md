# Production V2 PCM narration mixer — correction

## Identified audio defect

`src/production_v2/audio.py` formerly combined narration samples with
`max(existing_sample, new_sample)`. Audio samples are signed amplitudes,
not positive intensity scores. Comparing them discards negative half-cycles,
rectifies portions of speech, changes the spectral envelope and can introduce
harmonic distortion. This affects ordinary narration, not only overlap.

## Change and scope

Use linear signed integer PCM addition for each contributing segment and
saturate the total to the 16-bit range [-32768, 32767]. Existing quiet
demonstration bed, segment placement and output format are otherwise retained.
This avoids unexpected numeric wraparound if two clips overlap, but does
**not** make overlapping full-level narration acceptable: clipping is still
a failure detected by the existing audio QA and requires repair.

The protected-workflow manifest's monitored hash for the exact modified
production file was recomputed and updated. Other workflow guards, secrets,
branch policies and publishing controls were not changed.

## Validation and limitations

Focused tests generate real 16-kHz mono WAV samples, mix negative and
positive amplitudes, check the sample values after WAV decoding, and verify
that clipping on an overlapping signal is reported as a failure. The existing
end-to-end tests must pass unchanged before this change is merged.

This is not production verification of Hindi/Hinglish pronunciation,
loudness mastering, human listening, timing alignment or long-form media.
Those remain separate Phase 5 and Phase 6 acceptance requirements.
