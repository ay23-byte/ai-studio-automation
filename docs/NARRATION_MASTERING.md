# PN-008 Measured audio mastering

The standalone review-only mastering CLI reuses the existing audio QA
and adds two-pass measured loudness normalization, conservative speech EQ
and compression, optional sidechain music ducking and chapter-level
loudness measurements. It never overwrites original audio.

```bash
python -m src.narration_mastering --narration voice.wav \
  --output fresh-master-directory --target-lufs -16 --true-peak -1.5
```

Optional --music must be an authorized music asset supplied by the caller.
Optional --chapters takes the contiguous chapter-range JSON schema used by
speaker QA. The default targets are studio delivery choices, not a claim of
broadcast-standard compliance. Technical acceptance requires measured loudness
within 1 LU, true peak within 0.1 dB of the ceiling, zero detected clipped
samples, no long silence flagged, no more than 3 LU chapter spread, unchanged
source fingerprints, and duration preservation within 0.1 seconds.

Conservative EQ is fixed, not adaptive spectral correction. Chapter level
imbalances are flagged rather than automatically applying arbitrary gain
changes. Input noise-floor and clipping problems require regeneration.
Technical acceptance does not establish absence of perceptual distortion,
music licensing, speech intelligibility or professional listening quality.
This module is not yet wired into production assembly. Tests include a
synthetic FFmpeg signal; live narration and music-ducking acceptance remain
required. No production schedules or publishing policies are changed.
