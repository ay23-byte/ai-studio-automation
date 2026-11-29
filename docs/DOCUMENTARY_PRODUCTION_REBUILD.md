# Six-stage documentary production rebuild

## Objective

Replace the current long-form assembly workflow with a staged, evidence-led documentary production system. The target is a repeatable 18–30 minute, 16:9 investigative documentary with natural Hinglish narration, English-only subtitles, topic-specific visuals, clean mastered audio and a private-only YouTube release.

This is a rebuild of the documentary path. Shorts and Daily News Shorts must remain isolated and unchanged.

## Non-negotiable operating constraints

- No paid APIs, subscriptions or hosted rendering dependencies.
- Must remain viable on an Intel Iris Xe machine with 16 GB RAM; heavy local rendering is optional and bounded.
- Use free/open-source software and media with recorded provenance and license/credit metadata.
- Chatterbox is the preferred voice path. Do not silently fall back to Edge TTS or robotic narration for documentaries.
- Hindi-English code mixing must sound conversational; subtitles remain English only.
- Do not label generated reconstructions as archival footage or use generic stock as a universal fallback.
- Uploads are always PRIVATE, unscheduled, channel-verified and read back from YouTube.
- A build is not production-ready because CI passed or an MP4 exists. Every stage must produce inspectable evidence and meet its acceptance tests.

## Six production stages

### 1. Research and evidence engine

**Purpose:** establish what the documentary can responsibly say before expensive production begins.

Build:
- Source discovery and source-quality ranking; prefer primary documents, official datasets, peer-reviewed papers and reputable institutional material.
- Resolve and capture cited source pages before narration.
- Extract bounded article text and metadata from the actual page, preserving the exact URL, final URL, publisher, date and capture timestamp.
- A claim ledger for material factual, numerical, historical and scientific statements, with explicit source IDs and supporting passages.
- Cross-check dates, quantities, names and units against source text; detect unsupported, conflicting and stale claims.
- Separate verified source text from model-generated research notes. A URL existing is not evidence that it supports a claim.
- Fail early on missing source coverage, inaccessible primary sources, unsupported numbers or malformed references.

**Acceptance:** every material claim has at least one retrieved passage; numerical claims match source values/units; source pages are accessible and retained; unsupported or conflicting claims are removed, rewritten with uncertainty or block the build. The report must state that automated support checks are not proof of truth.

### 2. Script and editorial engine

**Purpose:** turn the research dossier into a coherent film rather than a long generated essay.

Build:
- Cold open, clear central question, viewer promise, context, escalating chapters, evidence reveals, counterarguments, consequences and resolved ending.
- Runtime planned from measured spoken words and actual TTS duration; target 18–30 minutes.
- Natural spoken Hinglish, mixed in the same sentence without forced translation or Romanized Hindi; English technical terms retained where natural.
- Pronunciation dictionary for names, acronyms, scientific terms and Indian-language code switching.
- Claim IDs embedded in script paragraphs and carried into the visual plan.
- Repetition, unsupported transitions, generic filler, chapter imbalance and pacing checks.
- Rewrites are bounded and validated; never pad to hit duration.

**Acceptance:** chapter/narration structure is complete, claim coverage is 100% for material factual statements, runtime is within the requested 18–30 minute range after synthesis, and editorial lint has no blocking defects.

### 3. Intelligent visual production engine

**Purpose:** choose the visual medium that explains each beat, not merely the easiest asset provider.

Visual routing:
- Real footage for observable real-world processes and contemporary places.
- Verified archival material for historical events, with item-level provenance and rights.
- Maps for geography, routes, borders and spatial change.
- Data graphics only when structured sourced values exist.
- Documents/source-page captures at the exact evidence moment.
- Manim for equations, mechanisms, mathematical and scientific explanations.
- Blender for spatial, physical, astronomical, engineering and environment-scale scenes.
- AI reconstructions only when disclosed and never passed off as documentary evidence.
- Presenter/avatar shots are brief accents, never a substitute for documentary visuals.

Build:
- Semantic scene classification from narration, claim IDs, category and time period.
- Topic-specific Manim/Blender scene library with a graceful, explicit unsupported-concept result.
- Search multiple free providers with source/license metadata and deduplicate near-identical assets.
- Per-shot relevance, provenance, rights, resolution, duration and repetition checks.
- No stock-query text, generic cards, fabricated documents or placeholder visuals in the final film.

**Acceptance:** every shot has a clear narration anchor; all evidence graphics have traceable source data; archival rights/provenance are complete; no unresolved semantic mismatches; no generic fallback is silently accepted. Visual coverage and presenter ratios are measured.

### 4. Narration and sound engine

**Purpose:** deliver clear, human-paced narration and a coherent soundscape.

Build:
- Chatterbox-first voice generation with an explicit provider contract; Edge and robotic fallback are rejected for documentaries.
- Hinglish phrase-language routing, pronunciation normalization, phrase/timing completeness and duplicate-phrase checks.
- Inspect the isolated narration stem for noise, clipping and missing/abnormally short speech before visuals are rendered.
- Conservative voice cleanup, EQ, compression, loudness normalization and true-peak control.
- One original instrumental cue per chapter, with timed boundary fades and narration-keyed side-chain ducking.
- Caller-supplied music must retain a licence/provenance record; no vocal tracks or unlicensed commercial recordings.
- Store chapter cue plans, audio measurements and a representative audition pack for regression tests.

**Acceptance:** clean stereo audio, target loudness and true-peak ceilings, complete non-duplicated narration timings, no Edge/robotic fallback, chapter-specific instrumental cues, and music ducked under speech. Regression samples are rendered and listened to during voice-engine changes. Automated metrics must not claim to prove naturalness.

### 5. Documentary edit and finishing engine

**Purpose:** assemble a film with deliberate pacing, continuity and visual storytelling.

Build:
- Narration-aligned EDL with sentence/word timestamps where available.
- Shot durations based on information density and visual motion, not uniform beat lengths.
- Chapter-specific visual progression, purposeful transitions, maps/graphics callouts, restrained sound design and consistent color treatment.
- Chapter-aware music cues and narration ducking.
- English subtitle generation and timing validation; no Hindi subtitle track.
- Credits, citations, license acknowledgements and final metadata.
- Resumable rendering, low-memory batching and CPU-friendly presets.
- Post-render FFprobe contract for 1920×1080, 30 fps, H.264/AAC, audio/video duration alignment and narration-master duration.
- EDL continuity checks for missing assets, invalid event ranges, unintended gaps/overlaps and runtime reconciliation.
- English SRT/VTT sidecar presence, cue parsing, cue ordering and narration-boundary checks.
- A machine-readable finishing report tied to the actual MP4 filename and file size; visual storytelling and perceived sync remain explicit human-review tasks.

**Acceptance:** narration and picture timing reconcile; EDL contains no missing assets or unintended gaps/overlaps; English subtitle sidecars are valid and time-bounded; final MP4 meets 1080p/16:9/30 fps/H.264/AAC delivery profile. Automated checks do not certify the absence of every black/frozen frame or translation quality; human inspection remains required.

### 6. Final QA, certification and private release

**Purpose:** prove that the exact output file meets the production contract before upload.

Build:
- Require the Stage 5 finishing report to be PASS and match the exact final MP4 filename and byte size.
- Generate a release QA certificate bound to the final MP4 SHA-256 and the Stage 5 report hash.
- Enforce an actual 18–30 minute programme runtime, 1920×1080, 30 fps, H.264/AAC and a complete media probe.
- Run FFmpeg black-frame and long-silence scans; block severe technical gaps and retain borderline intervals as warnings.
- Keep the machine-only release path non-interactive without fabricating human approvals; preserve explicit limitations about factual truth, rights, visual storytelling and perceived narration quality.
- One machine-readable production report joining research, editorial, visual, audio, edit, rights and technical QA.
- Hash every release artifact and bind the certificate to the exact MP4.
- Run FFprobe, black/silence detection, frame sampling, repetition detection, subtitle checks, audio metering, asset-rights checks, source/claim coverage and visual semantic screening.
- Fail closed on missing reports, unresolved blocking defects, unsupported claims, missing rights, invalid duration or hash mismatch.
- Upload only the certified file as PRIVATE, unscheduled, to the verified channel; read back privacy, channel and processing state.
- Preserve all reports, source captures, licenses, credits, subtitles and final MP4 as workflow artifacts.

**Acceptance:** only a current certificate for the exact MP4 can reach the uploader; the YouTube read-back confirms PRIVATE, no schedule and the expected channel. Public publishing is never part of this workflow.

## Delivery sequence

1. **Foundation and audit contract:** define stage artifacts, acceptance rules and regression fixtures without changing Shorts.
2. **Stage 1 — Research/evidence:** source text extraction, claim-to-passage checks, source coverage and fail-fast preflight.
3. **Stage 2 — Editorial:** chapter architecture, claim-aware script lint, runtime and Hinglish pronunciation.
4. **Stage 3 — Visuals:** semantic routing, topic-specific animation coverage, asset provenance and relevance gates.
5. **Stage 4 — Audio:** actual Chatterbox output validation, cleanup, loudness, music ducking and regression auditions.
6. **Stage 5 — Editing:** narration-aligned EDL, chapter-aware audio/visual finishing, subtitles and resource-aware render.
7. **Stage 6 — Certification/release:** integrate the gates, test a full documentary and allow automatic PRIVATE upload only after certification.

Each stage is delivered as a separate reviewable PR with tests and a clear rollback boundary. Do not merge a stage simply because its unit tests pass.

## Production trial and readiness decision

The first end-to-end trial must use a science/history topic with a mix of primary sources, maps, real footage, archival material, data and original animation. Inspect the rendered MP4 at multiple points across every chapter; listen to the complete audio; inspect subtitle timing and credits; compare every material claim to captured source passages.

The documentary pipeline remains **EXPERIMENTAL** until a complete 18–30 minute trial passes all six stages and the exact MP4 is successfully uploaded PRIVATE and read back. A successful CI run alone is not a production-readiness claim.
