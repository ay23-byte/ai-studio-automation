# Song Builder architecture

## Goal

Add a fourth, independent production pipeline to `ai-studio-automation` for complete original songs. It supports both **vocal songs** and **instrumentals**, multilingual lyrics and vocal delivery, and full-song durations. The existing Standard/General Shorts, Daily News Shorts, and Longform Documentary pipelines remain unchanged in behavior.

This is an architecture contract, not a claim that a professional AI singing model is already integrated. Implementation must prove each production stage with generated artifacts and listening/measurement tests.

## Non-negotiable constraints

- Zero paid infrastructure and no mandatory paid API, hosted inference endpoint, subscription, or metered service.
- Offline-first orchestration and deterministic local fallbacks.
- CPU-compatible control plane; optional local accelerator/model workers are adapters, never hard dependencies.
- Do not use speech TTS as a substitute for singing.
- Never label a MIDI arrangement, sine-wave preview, or instrumental bed as a finished song.
- Model weights, datasets, SoundFonts, samples, and plugins must pass license and redistribution checks before inclusion. Do not commit large model weights to Git.
- Song pipeline has its own config, output directory, job types, QA, and workflow. It must not change defaults or release gates for the three video pipelines.

## System context

The repository already has shared audio/video utilities. Reuse them narrowly:

- `core/ffmpeg_utils.py`: FFmpeg discovery, command execution, timeouts, probing, safe path handling.
- `core/audio_quality.py`: loudness, true-peak, clipping, silence, and narration/audio screening primitives. Extend with song-specific checks rather than weakening current video thresholds.
- `core/audio_production.py`: existing original synthesized underscore for video narration. It is not a full-song generator; do not route Song Builder output through it as the composition engine.
- `core/voice.py`: narration/TTS. It is not a singing synthesizer; do not use it to claim vocal-song support.
- Existing uploader/release code may be integrated only through a separate song publishing adapter after song artifacts pass their own certification. Keep current video upload behavior untouched.

## High-level architecture

```text
Song brief (JSON/YAML/UI/CLI)
        |
        v
Brief validation + language/rights policy
        |
        v
Song job planner (vocal | instrumental | both)
        |
        +------------------------------+
        |                              |
        v                              v
Lyrics & section planner         Instrumental composition
(multilingual, optional)          (tempo, key, harmony, form)
        |                              |
        v                              v
Singing generation adapter       Arrangement/MIDI adapter
(local model, optional)           (local instruments/SoundFont)
        |                              |
        +---------------+--------------+
                        v
                Stem normalizer
                        |
                        v
           Arrangement + vocal production
       (editing, tuning if licensed, harmonies,
        effects, transitions, stem alignment)
                        |
                        v
                Mix & mastering
        (FFmpeg/local DSP; LUFS/true peak/phase)
                        |
                        v
            Song-specific quality gate
                        |
            +-----------+------------+
            |                        |
            v                        v
      WAV/FLAC master           MP3/AAC preview
      stems + MIDI              artwork/metadata
            |                        |
            +-----------+------------+
                        v
            Optional lyric video/visualizer
                        |
                        v
         Optional private YouTube publishing
```

## Package boundaries

Create a separate package, `song_builder/`, rather than adding song logic to the large video orchestration module.

| Module | Responsibility |
|---|---|
| `song_builder/brief.py` | Typed brief, schema validation, defaults, duration and language rules |
| `song_builder/planner.py` | Song form, section lengths, BPM/key, requested deliverables |
| `song_builder/languages.py` | BCP-47 language tags, script detection, code-switch segment metadata, pronunciation hints |
| `song_builder/lyrics.py` | Optional lyric drafting/structure, syllable and prosody checks; never silently translate names |
| `song_builder/composition.py` | Chords, melody, bass, rhythm, arrangement events, MIDI |
| `song_builder/providers/base.py` | Provider contracts, capability declarations, health checks |
| `song_builder/providers/local_music.py` | Optional local text/audio-to-music generation adapter |
| `song_builder/providers/local_singing.py` | Optional local singing voice generation adapter (singing, not TTS) |
| `song_builder/providers/soundfont.py` | Offline MIDI-to-audio renderer using a user-installed/licensed SoundFont |
| `song_builder/stems.py` | Stem import, alignment, sample rate/channel normalization |
| `song_builder/mix.py` | Gain staging, EQ, compression, reverb, stereo and stem balance |
| `song_builder/master.py` | Loudness normalization, true-peak ceiling, export formats |
| `song_builder/quality.py` | Duration, silence, clipping, loudness, sample rate, channel, stem and integrity QA |
| `song_builder/pipeline.py` | Stage orchestration, resumable job manifest, failure classification |
| `song_builder/cli.py` | Build, validate, doctor, list-providers, render-preview commands |

Provider adapters must declare: supported languages/scripts, vocal/instrumental capability, maximum practical duration, required RAM/VRAM, CPU support, model/license identifier, offline status, and expected output stems. A provider is selected only if it meets the requested brief and machine capability.

## Song brief contract

A brief should support at least:

- `title`, `genre`, `mood`, `theme`, `tempo_bpm`, `key`, `time_signature`
- `song_type`: `vocal`, `instrumental`, or `both`
- `duration_seconds`: full song by default; configurable target, normally 120–360 seconds, with a documented supported ceiling
- `languages`: array of language tags; mixed-language/code-switching is allowed within a song
- `lyrics_mode`: user-supplied, generated, or instrumental-only
- `vocal_style`: range, gender presentation if requested, delivery, harmonies; optional and not inferred
- `arrangement`: instruments, energy curve, section structure, references described by attributes (not imitation of a living artist)
- `deliverables`: master WAV, MP3/AAC, instrumental, vocal stem, backing stems, MIDI, lyrics, metadata, optional visualizer
- `publishing`: disabled by default; if enabled, private upload only unless the user explicitly changes it

For `both`, the job must deliver a vocal mix and a matching instrumental mix from the same arrangement, with aligned stems and consistent duration. For `instrumental`, lyrics and vocal synthesis are skipped. For `vocal`, singing is required; speech synthesis is not an acceptable fallback.

## Zero-cost execution model

1. **Control plane:** Python orchestration and FFmpeg on the existing runner/local machine. No paid hosted service.
2. **Baseline renderer:** MIDI plus locally installed, license-cleared SoundFont/instruments. It proves arrangement/export behavior but is not described as AI-generated studio-quality audio.
3. **Optional model worker:** local CPU/GPU if compatible; an optional free notebook/ephemeral accelerator can be evaluated separately, but availability, quotas, session limits, and model terms are not guaranteed. The pipeline must continue to work without it.
4. **Cache:** model files are user-provided or downloaded from approved sources with pinned revisions and license records; cache outside Git and avoid repeated downloads.
5. **No credentials required:** paid API keys are never required. Optional external integrations must be off by default and clearly marked as non-zero-cost if they introduce usage billing.

### Hardware honesty

The user's Windows machine has Intel Iris Xe integrated graphics and 16 GB RAM. It is suitable for orchestration, editing, FFmpeg, MIDI composition, and modest CPU rendering. It must not be assumed capable of running large neural music/singing models at full-song duration. The system should preflight RAM/VRAM and select a compatible local provider or stop with an actionable diagnostic; never silently downgrade a requested vocal song to TTS or a sine-wave demo.

Zero infrastructure spend is a constraint, not a promise of unlimited free GPU time or guaranteed commercial-grade neural vocals. The first milestones should produce valid complete arrangements and masters; neural singing quality is certified only after actual full-song listening tests on the target execution environment.

## Artifact contract

Each run writes to `output/songs/<job_id>/` and includes:

- `brief.json`, `job_manifest.json`, `provider_report.json`
- `lyrics.txt` and `lyrics_timing.json` when vocals are requested
- `arrangement.json`, `arrangement.mid`
- `stems/` with explicit stem names and shared start/end/sample-rate conventions
- `master_vocal.wav`, `master_instrumental.wav` (as applicable)
- `preview.mp3` (and optional alternate formats)
- `quality_report.json`, `mix_report.json`, `license_manifest.json`
- optional `artwork.png`, `visualizer.mp4`, `youtube_metadata.json`

Every artifact records source/provider/model version, settings, duration, sample rate, bit depth, channels, and license provenance. Failed jobs preserve logs and intermediate artifacts for diagnosis.

## Song-specific quality gates

A job cannot be marked complete until all requested outputs exist and pass:

- Exact/allowed duration tolerance and no accidental truncation.
- Audio decodes end-to-end; no empty, corrupt, or silent output.
- No unintended long gaps, clipping, DC offset, or abrupt endings.
- Master loudness and true peak measured and reported; targets configurable by release format.
- Vocal/instrumental versions are time-aligned; stems sum coherently.
- Multilingual lyric coverage and language metadata match the brief.
- Vocal job contains actual sung performance; a classifier alone is insufficient—full-track human listening is required for first provider certification and sampled listening for each production release.
- License manifest is complete for all model weights, SoundFonts, samples, and supplied assets.
- Reports distinguish PASS, REVIEW, and FAIL; automated measurements never claim artistic quality.

## Isolation and compatibility rules

- Add a dedicated `song-builder.yml` workflow; do not edit or replace `make_shorts.yml`, `daily-news-auto-short.yml`, `make_longform.yml`, or their release workflows.
- Add only namespaced `SONG_BUILDER_*` environment variables.
- Use a separate `output/songs/` root and separate job type/status namespace.
- Do not change shared audio defaults, TTS routing, video release certification, or protected workflow manifest for the first Song Builder milestone.
- Shared helper changes require regression tests for all three existing video modes.
- Publishing is a separate optional stage; default output is artifact-only and any YouTube upload defaults to private.

## Security and rights

Never commit OAuth tokens, API keys, model weights, private user vocals, or generated personal voice models. Store credentials in GitHub Actions secrets only when an optional integration requires them. Require explicit permission for voice cloning; do not clone a real person's voice without consent. Track commercial-use restrictions and attribution for every model, SoundFont, sample, and dataset. A model being free to download does not automatically make its output commercially licensable.
