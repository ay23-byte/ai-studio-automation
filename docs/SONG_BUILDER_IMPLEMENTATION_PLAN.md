# Song Builder implementation plan

This plan adds a fourth pipeline to `ay23-byte/ai-studio-automation`. It does not replace or refactor the existing three production pipelines.

## Delivery strategy

Build in small PRs with one independently testable milestone per PR. Do not merge a later stage while an earlier stage has failing CI or missing output evidence.

| Phase | Scope | Completion evidence |
|---|---|---|
| 0. Architecture | Requirements, package boundaries, artifact contract, zero-cost constraints | Architecture reviewed; no existing pipeline files changed |
| 1. Core contracts | Brief schema, multilingual language metadata, planner, job manifest, CLI validation/doctor | Unit tests for vocal/instrumental/both, mixed languages, full-song durations, invalid briefs |
| 2. Offline composition | Song form, chords, melody, bass/rhythm events, MIDI export, local SoundFont adapter | Render a complete 2–6 minute arrangement locally; MIDI parses and audio is non-empty |
| 3. Instrumental production | Instrumental generation adapter contract, stem alignment, mix/master and export | Full-length instrumental WAV + MP3, measured QA report, listenable sample reviewed |
| 4. Vocal production | Singing-provider interface, multilingual lyric segmentation, singing synthesis, vocal editing/harmonies | Actual sung vocal (not spoken TTS), complete song, language switches tested, full-track listening report |
| 5. Both-mode delivery | Render vocal and instrumental mixes from same arrangement; aligned stems | Both masters match requested duration and share tempo/form; automated alignment test |
| 6. Quality and provenance | Song QA, loudness/true peak, clipping/silence checks, provider/license manifest, resumability | Negative tests catch silent, clipped, truncated, misaligned, or unlicensed inputs |
| 7. Workflow integration | Dedicated manual `song-builder.yml`, artifact upload, bounded timeouts/cache | Workflow produces and uploads artifact without triggering the other three pipelines |
| 8. Dashboard and publishing | Separate dashboard entry; optional private YouTube upload using existing uploader adapter | Dashboard tests; private upload integration test with mocked uploader; real upload only when explicitly enabled |
| 9. Certification | End-to-end test matrix across song type, languages, durations and available hardware | Real generated outputs, full-length listening notes, QA reports, CI green |

## Phase 1: core contracts

Create `song_builder/` as a package. Keep the brief schema versioned and reject unknown or unsupported values clearly.

Minimum CLI:
- `song-builder validate --brief <path>`
- `song-builder doctor`
- `song-builder providers`
- `song-builder build --brief <path> --output <dir>`

The `doctor` command reports Python, FFmpeg/FFprobe, available RAM, accelerator visibility, model cache state, and installed local instrument backends. It must not download multi-gigabyte weights.

## Phase 2–3: full instrumental path

Start with a deterministic composition engine and MIDI export, then connect a local SoundFont renderer only when a license-cleared SoundFont is available. Build a full song form (intro, verse, pre-chorus, chorus, verse, chorus, bridge, final chorus, outro) with configurable structure; do not simply loop a 10-second bed to claim a full song.

Provide instrumental stems where possible and keep a consistent sample rate, bit depth, channel count, and timeline. Create a complete WAV master and compressed listening preview. The deterministic renderer is a fallback/reference implementation, not the final professional sound-generation milestone.

## Phase 4–5: vocal and both modes

Treat singing as a dedicated capability. The adapter must return sung audio plus metadata and must identify model/license/version. No Edge TTS, Chatterbox speech mode, or other narration engine may be substituted for singing.

Multilingual handling:
- Accept a list of language tags and per-line/per-section language labels.
- Preserve original script (Latin, Devanagari, etc.) and Unicode text.
- Use language-specific pronunciation/phoneme preprocessing only when supported by the chosen singing provider.
- Permit code-switching at phrase/line boundaries and test mixed-language lyrics.
- If a provider cannot sing a requested language, fail with a clear capability report rather than silently translating or using speech TTS.

For `both`, derive the vocal and instrumental master from the same project/arrangement. The instrumental version must not be a separate unrelated generation.

## Phase 6: quality and provenance

Extend or wrap the existing FFmpeg audio analysis helpers without changing their current video behavior. Establish song-specific targets in a separate config. Tests must cover:
- duration mismatch and truncated files;
- empty/corrupt files and near-silence;
- clipping and true-peak overs;
- unintended silence and abrupt cutoffs;
- sample rate/channel mismatch between stems;
- stem timing offsets;
- missing lyrics language metadata;
- missing provider/model/license provenance.

Automated checks measure technical properties. They cannot certify melody, lyrics, singing naturalness, emotional delivery, or commercial suitability. Keep a human listening certification record.

## Phase 7: GitHub Actions integration

Add a dedicated `.github/workflows/song-builder.yml` workflow with:
- `workflow_dispatch` inputs for brief path, song type, duration, languages, and output artifact name;
- least-privilege `contents: read` permissions;
- a bounded job timeout and cache for approved model files;
- CPU-only default runner; optional accelerator job only when a genuinely free, authorized worker is configured;
- artifact upload for masters, stems, reports, MIDI and lyrics;
- no YouTube upload in the first workflow;
- no edits to the existing three pipeline workflows.

Do not schedule expensive full-length generation by default. PR CI should run small deterministic tests and a short smoke render; full-song tests run manually or on a dedicated worker to control time and disk usage.

## Phase 8: dashboard and publishing

Expose Song Builder as a separate page/entry. Keep its settings namespaced and job state isolated. Reuse the existing uploader only behind an explicit publishing flag and private-by-default visibility. Artifact generation must succeed without YouTube credentials.

## Test matrix

| Case | Expected behavior |
|---|---|
| Vocal, English, 3 min | Actual sung full-length vocal master; lyrics and vocal metadata |
| Vocal, Hindi, 3 min | Actual Hindi singing; preserve Devanagari text |
| Vocal, Hinglish, 3 min | Phrase-level code-switching; no speech-TTS fallback |
| Vocal, multilingual, 4 min | Language-tagged lines; provider capability verified |
| Instrumental, multilingual brief, 3 min | Instrumental only; no vocal dependency |
| Both, Hindi/English, 4 min | Vocal + aligned instrumental master from one arrangement |
| Duration 30 sec | Explicit short-form test mode only; not mistaken for full-song acceptance |
| Duration 2–6 min | Full-song acceptance range |
| Unsupported provider/language | Actionable failure with no silent downgrade |
| No model installed | Doctor reports unavailable; deterministic arrangement mode remains usable |

## Definition of done

The Song Builder is production-ready only when:
1. Vocal, instrumental, and both modes produce every requested artifact.
2. Full-length outputs are generated in the requested language(s) and duration.
3. Vocal mode contains singing, not narration.
4. Actual WAV/MP3 outputs have been opened, decoded, measured, and listened to.
5. Quality and license reports are included.
6. CI passes and the dedicated workflow produces a downloadable artifact.
7. Existing Standard Shorts, Daily News Shorts, and Longform Documentary regression tests remain green.
8. No paid API or infrastructure is required for the documented baseline path.

A phase is not complete because a module imports or a workflow YAML parses. Record the exact run, artifact names, measurements, provider/model versions, and listening findings.
