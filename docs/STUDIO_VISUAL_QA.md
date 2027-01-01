# Studio visual screening — evidence and limitations

The unified review-only Studio Controller now reuses the repository's
`core.visual_consistency.media_picture_problem` for severe exposure defects
after full technical video decoding and audio analysis. It samples three
representative video frames, inspects exposure and tonal detail, and blocks
the local review package if a severe picture defect is detected or the
screening invocation fails.

The `studio_quality.json` report records `checks.visual=FAIL`, the
specific observed picture defect and `release_eligible=false`. When no
defect is measured the visual field stays `REVIEW`, never `PASS`: a
three-frame scan cannot prove semantic visual relevance, factual accuracy,
licensing, font readability, originality, animation fidelity or continuity
across the entire video.

This component adds no third-party provider and does not change the
production workflow's human review or private publishing rules. Real
full-film, frame-by-frame and semantic QA, per-scene repairs, repeated
long-form runs, and human signoff remain separate acceptance requirements.

Tests cover a severe defect, a clean-but-still-unreviewed sample, and a
scanner timeout. Existing audio quality, copyright and source-based
release guards remain mandatory.
