# Mission 03 — Professional Multilingual Narration and Audio Production

Audit-first record of the narration and audio subsystem, and what was changed against
that audit. Rules inherited from Missions 01/02: nothing is `VERIFIED` without an executed
command and observed output; unit evidence never upgrades a claim to production-verified;
gates are not relaxed to obtain green, and compliance fields do not default to "yes".

**Baseline:** `main` after PR #592 (Mission 02 merged).
**Branch:** `arena/85f59532-ai-studio-automation`.

## Measured baseline, before any edit

| Measurement | Result |
|---|---|
| Narration code surface | `core/voice.py` 1,583 lines; `src/narration_*` 12 modules, ~3,000 lines; `core/production_speech.py` 337; `core/audio_quality.py` 292; `core/documentary_audio_engine.py` 244 |
| Synthesis entry points | **Two**: `core/voice.py:synthesise` (provider adapter) and `core/production_speech.py:synthesise_checked` + `production_session` (checked wrapper). Not fragmented. |
| Pipelines using the shared engine | **All three.** Shorts + Documentary through `core/pipeline.py:_voice_stage` (:313-370, called at :1383 and :1852); Daily News through `core/news_short_production.py:332-353`. Same `production_session` / `synthesise_checked` / `record_session` / `verify_report` quartet. |
| PN-series ledger | 16 milestones; **PN-015 (3×3 repeated multilingual) and PN-016 (18-case duration matrix) are already VERIFIED** (runs 51082196103, 51021699138). Seven rows carry `NOT_STARTED` in the *verification* column: PN-001, 002, 003, 004, 012, 013, 014. |
| Chatterbox installed locally | No — CI-only (`narration-live-smoke.yml` pins `chatterbox-tts==0.1.7`). Any claim about the model's behaviour must come from a dispatched run, not this sandbox. |
| ASR verification | Local Whisper (`PN-005`, VERIFIED), Qwen ASR + worker, Hindi Wav2Vec2 secondary (`PN-013`), speaker ECAPA (`PN-007`, VERIFIED) |
| Audio chain | EQ ✓ `equalizer=f=250:g=-1.5` · compression ✓ `acompressor` · two-pass loudnorm ✓ · true-peak ✓ `alimiter=limit=0.70` + TP target · narration-priority sidechain ducking ✓ `sidechaincompress` · **de-essing: absent** |
| Pronunciation | Mechanism ✓ (`_apply_pronunciation_map`, single pass, longest-first, word-boundary aware) · data ✗ — only the flat `TTS_PRONUNCIATION_MAP` env var; no shipped vocabulary |

## Findings that changed the work

1. **RC-10 was in scope and was real.** The defect Mission 01 diagnosed and deliberately
   left unrepaired sits squarely under items 7/15–17. Two independent bugs, one root
   behaviour: *unconstrained accumulation*. `tokens()` erases punctuation before the number
   parser runs, so "fifteen, nineteen forty-five" arrives as `15 19 40 5` and summed to
   **`num79`**, while the authored "15, 1945" summed to **`num1960`** — a correct narration
   reported as defective, and (because the merge was symmetric) a wrong number able to agree
   with itself. Separately, a minus was permitted after a digit, so the authored range
   `1945-1947` was read as `1945` and `-1947` and any two adjacent digit runs summed into an
   invented value such as `num3892`.
   *Fix:* continuation is now decided by **grammar**, not punctuation — a value extends a
   number only if it can be a real component of the same spoken number. Mission 01's
   abandoned approach was punctuation grouping; that failed precisely because the separators
   no longer exist at the parse site.

2. **`TTS_DELIVERY_PROFILE` was inert.** All three workflows declare
   `general_shorts` / `daily_news` / `longform_documentary`, and the value is written into
   two report fields and hashed into the voice signature — but **no synthesis code reads it**.
   Three distinct names, one identical delivery; the documentary differed only via
   `CHATTERBOX_PLAYBACK_SPEED=0.90` and `TTS_PROSODY_PROFILE=documentary`.

3. **Chatterbox publishes under an unattributed voice.** With no reference configured,
   `chatterbox_reference_fingerprint()` returns the constant string `"default-speaker"`, and
   no reference audio is tracked in git. Two builds months apart on different model versions
   record the *same* identity while the underlying speaker may differ. Voice-conditioned
   synthesis is always a clone; here the cloned person is unnamed, unhashed and unlicensed in
   the repository. That is simultaneously an item 25 gap and a silent break in the item 11/12
   consistency claim.

4. **The gate seam I nearly got wrong.** My first version of the voice-authorization check
   landed inside `if fmt == "shorts":` **and** `if not require_human_review:` — so it would
   have been skipped for every human-reviewed release, which is the normal path for
   documentaries and news. Moved to function level; the test that exposed it is now the test
   that pins it.

## Item status

| # | Item | Status | Evidence / gap |
|---|---|---|---|
| 1 | Audit engines and adapters before change | VERIFIED | This table; measured entry points, line counts, per-pipeline call sites. |
| 2 | Complete/verify outstanding PN milestones | **IN PROGRESS** | PN-015/016 already VERIFIED historically; re-verification dispatched — live smoke run **52072402077**. PN-001/002/003/004/012/013/014 need live evidence, not new code. |
| 3 | Consolidate into one shared production engine | VERIFIED (already true) | Three pipelines, one engine — measured at the call sites above. No consolidation was needed, and none was invented. |
| 4 | English, Hindi, Hinglish | VERIFIED | Routing in `core/voice.py` + `make_shorts.yml`; `production-speech` matrix green for all three languages on Mission 02 CI. |
| 5 | Context-aware Hindi-English code-switching | IMPLEMENTED | `hinglish_phrases` / `conditional_phrases` in `src/narration_hindi_pronunciation.py`, gated by `STUDIO_HINDI_TTS_PRONUNCIATION_POLICY`. |
| 6 | Roman Hindi and Devanagari mixed with English | IMPLEMENTED | `_ROMAN_HINDI` lexicon, `_HINDI_LOANWORDS`, script-aware token routing. |
| 7 | Pronunciation dictionaries for six classes | **IMPLEMENTED (new)** | `config/pronunciation_lexicon.json` + `src/pronunciation_lexicon.py`: all six classes present, every entry citing checkable evidence, unknown/conflicting/speculative entries rejected at load. |
| 8 | Semantic text normalization | IMPLEMENTED + FIXED | `core/spoken_numbers.py` and the QA canonicalizers normalize without changing meaning; RC-10 removed the case where normalization *changed the value*. |
| 9 | Context-aware emotional delivery (six intents) | PARTIAL (new module) | `src/narration_delivery.py` names and resolves intents, and reports which declared profiles are inert. **`curiosity` and `educational_clarity` are reported unavailable, not approximated** — the engine's own contract states these are phrase delivery controls, not word-level emphasis. No numbers were changed: see the decision below. |
| 10 | Natural pacing, emphasis, rhythm, pauses | IMPLEMENTED | `_pause_after`, `edit_rhythm`, `TTS_OPENING_RATE`/`TTS_CLOSING_RATE`, contextual spreads. |
| 11 | Consistent speaker identity in long-form | VERIFIED (PN-007) with a caveat | ECAPA MATCH is required per build. Caveat added by item 25: cross-build identity is unverifiable while the speaker is `"default-speaker"`. |
| 12 | No abrupt speaker change at language transitions | IMPLEMENTED | `voice_changed` report field, fixed Hinglish Edge voice policy. |
| 13 | Phrase-level and sentence-level generation | VERIFIED | News synthesises per scene phrase; Shorts sentence chunks; `_speech_chunks`. |
| 14 | Word-level timestamps + confidence | PARTIAL | `src/narration_word_alignment.py` produces timings; PN-014 (Whisper bundles, 1500-word cap) is still unverified. |
| 15 | Independent multilingual ASR verification | VERIFIED (PN-005/013) | Local Whisper + Hindi Wav2Vec2 secondary + Qwen ASR. |
| 16 | Compare recognized speech against intended script | **FIXED** | `score()` — now correct for adjacent numbers, which it previously was not. |
| 17 | Detect missing/repeated/mispronounced words | VERIFIED | Fail-closed confirmed on seven adversarial cases after the fix; the gate refuses PASS while any phrase is `uninspected`. |
| 18 | Automatically regenerate defective phrases | VERIFIED (PN-006) | Bounded regeneration, ≤3–4 attempts. |
| 19 | Revalidate repaired narration | VERIFIED | `src/narration_phrase_repair.py` re-screens accepted phrases; accepted manifest count is checked. |
| 20 | Professional audio processing (six functions) | **COMPLETED** | Noise/EQ/dynamics/loudness/TP all pre-existing; **de-essing was absent and is now implemented** as a measured, conditional, reported step. |
| 21 | Prevent clipping, silence, discontinuities | VERIFIED (PN-008) | `inspect_narration` / `inspect_audio` gate clipped_samples and long_silence_count; non-peak failures do not retry (pinned). |
| 22 | Narration-aware music ducking | VERIFIED | `sidechaincompress` keyed off the narration stem; `narration_priority: True`. |
| 23 | Subtitle/animation timing from actual audio | VERIFIED | Durations come from probes of the generated audio, not script estimates. |
| 24 | Integrate into all three pipelines | VERIFIED (engine) | Measured at the call sites. New: lexicon, delivery and licensing records are emitted by `synthesise()` for every pipeline. |
| 25 | Only licensed models and authorized voices | **IMPLEMENTED as a register** | `config/voice_licensing.json` + `src/voice_licensing.py`. `edge` authorized; `chatterbox`/`nvidia` recorded **unreviewed** with the evidence they lack; `groq` unauthorized. Honest gap: the Chatterbox weights licence is not reviewed in this repository. |
| 26 | No unauthorized cloning or paid providers | **BLOCKING** | Unregistered engine or paid cost class blocks the release gate outright, regardless of flags. |

## Two decisions worth arguing with

**I did not change how any voice sounds.** Items 9 and 20 both invite it. The prosody numbers
are pinned across `test_narration_contextual_delivery.py`, `test_voice_pacing.py` and others as
the *certified envelope* PN-003/PN-012 were qualified against — including an explicit
"these are phrase delivery controls, not word-level emphasis or emotion". Editing them to make
a delivery profile look effective would be an acoustic change validated by nothing but a green
test. So: delivery is now **named, resolved and reported**, `profile_is_consulted()` says
plainly which declarations are inert, and activation of new acoustic behaviour is recorded as
a listening-review decision, not merged as a side effect.

**De-essing ships complete but default-off.** Same reasoning, plus two bugs the measurement
caught while I built it:
- my first comparison was **inverted** — it applied the maximum 7 dB cut to the *smoothest*
  signal, i.e. it would have dulled every narration in the studio while looking like a feature;
- a digital-silence file measures **0.0 dB relative**, the most-sibilant reading the scale
  allows, and took the full cut. `MIN_SIGNAL_DB` now refuses a ratio between two noise floors.

With the flag on, a harsh sample measures −11.5 dB, gets a 2.8 dB two-band cut and
re-measures −13.8 dB; smooth and normal samples are left entirely untouched. The measurement
window is bounded (45 s, centred) so an optional check never costs more than the mastering
pass it feeds.

## Verification so far (executed)

| Run | Result |
|---|---|
| Phrase QA + lexicon + spoken numbers | **121 passed** |
| Delivery + licensing units | **41 passed** (18 subtests) |
| Mastering incl. de-essing | **14 passed** (8 subtests) |
| Release/gate/publish/review subset | **689 passed, 0 failed** (391 subtests) |
| Narration/voice/TTS/shorts/news subset | **938 passed, 0 failed** (427 subtests) |
| Full suite | running — recorded in `docs/engineering_ledger.md` on completion |
| PN-015 live smoke, real Chatterbox + Whisper + ECAPA | **run 52072402077 PASS** at `9fd7a6f`; **run 52082717374 PASS** at `af738c3` (PR-triggered); run 52076264763 exited 2 at `7594b3c` and did not repeat — attributed to provider nondeterminism, see below |
| PR #593 CI at `af738c3` | `unit-tests`, `ffmpeg-smoke`, `preflight` ×3, `production-speech` ×3, `smoke` — all PASS |

## A failed live run whose cause was unreadable — and what that fixed

Run 52076264763 exited 2 at `7594b3c`. In `tools/repeated_narration_smoke.py` that exit code means
only "the aggregate verdict was not PASS". Nothing more could be read from this sandbox: step stdout
and the result artifacts are served from blob storage, which is outside the allowed egress, and
`narration-live-smoke.yml` is immutable per `docs/audit/protected-workflow-manifest.json`. Two later
runs — `98b205b` (tests-only delta) and the PR-triggered `af738c3` — both PASSed, so the failure is
attributed to live-provider nondeterminism rather than to these changes, and that attribution is
stated as inference, not as a root cause. The defect that *was* fixable is observability: the harness
now annotates the failing gate per language and the repeat-level failure modes, so the next failed
live run is diagnosable through the check-run annotations API alone.

## Remaining work

1. Collect the PN-015 live result and re-dispatch PN-016 for this head; then upgrade item 2.
2. Item 7 breadth: the lexicon ships evidence-cited seeds, not a complete dictionary. Growing
   it needs per-word sources, which the loader now forces.
3. Items 9/20 activation: a listening session to decide whether `curiosity` /
   `educational_clarity` are worth a word-level emphasis mechanism, and whether
   `STUDIO_DEESS=1` should be the production default.
4. Item 25 closure: review the Chatterbox weights licence and the bundled speaker's
   provenance, and supply a channel-owned reference recording so `identity_verified` can be
   true; until then the gate reports `voice_license_reviewed: WARN` on every Chatterbox release.
5. Item 14: verify PN-014 word-timing bundles and expose per-word confidence.
