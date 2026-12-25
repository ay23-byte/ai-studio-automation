# Engineering Ledger — Autonomous Production Studio Mission

Single persistent ledger for the master engineering mission. Machine-readable twin:
`docs/engineering_ledger.json`. Status vocabulary: `NOT_STARTED`, `PARTIAL`,
`IMPLEMENTED`, `INTEGRATED`, `VERIFIED`, `BLOCKED`. Rules: no skip counts as a pass;
mocked/unit evidence never upgrades `VERIFIED`; gates are never relaxed to obtain green
CI; every `VERIFIED` entry links a genuine non-mocked run with commit SHA + evidence.

**Baseline:** `main` at `4177758e` (Merge PR #574).  
**Working branch:** `arena/6e6115bb-ai-studio-automation` (PRs #563–#569, #571 `b2f19999` / `main` validate `51564937858` SUCCESS, #573 `a799b172` / `main` validate `51568571051` SUCCESS, and #574 `4177758e` / **6/6** CI `51569205527` merged; open PR #570 & draft PR #572 left untouched).  
**Benchmark report:** `docs/REFERENCE_QUALITY_BENCHMARK.md`.

## Capability audit (updated 2026-12-24)

| Capability | State |
|---|---|
| Repo read/write, branch/PR, shell, CI logs (API) | Available |
| Artifact/log downloads from `*.blob.core.windows.net` | Blocked by sandbox egress (EOF) — use run annotations/API |
| GPU | None (2 CPUs, 3.8 GiB RAM, 20 GB disk free) |
| Network | GitHub/npm/PyPI available; YouTube OAuth not configured locally |
| FFmpeg | `.venv` + `imageio-ffmpeg` (`ffmpeg-linux-x86_64-v9.0.2`) available via `FFMPEG_BINARY`; `ffprobe` not installed locally |
| `cairosvg` / `libcairo2` | `cairosvg` import fails (`no library called "cairo-2"`) |
| Manim, Blender, Docuframe | Not installed (`BLOCKED` pending provisioning) |
| Reference benchmark videos (Japan / China) | Not present in workspace or sandbox (limitation documented honestly in `docs/REFERENCE_QUALITY_BENCHMARK.md`) |

## Baseline Requirements (denominator strictly preserved: 32)

| ID | Title | Impl | Integ | Verif | Evidence / blocker |
|---|---|---|---|---|---|
| PN-001 | Unicode-safe pronunciation overrides (PR #529) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Recovered from merged PR #529 (2026-12-18). Covered historically by PN-015/016 live audio runs; individual artifact re-audit egress-blocked. |
| PN-002 | Hindi/Hinglish scientific pronunciation rules (PR #530) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Recovered from merged PR #530. Covered downstream by PN-015/016 live audio runs. |
| PN-003 | Narration pauses and prosody controls (PR #531) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Recovered from merged PR #531. Flat rate `-6%/+0Hz` pinned per D2 in `production_session`. |
| PN-004 | Chatterbox delivery profiles (PR #532) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Recovered from merged PR #532. Used for English qualified routing (PR #557). |
| PN-005 | Independent narration phrase inspection (local Whisper, zero-edit) | IMPLEMENTED | INTEGRATED | VERIFIED | Run 51082196103 (PN-015) + run 51021699138 (PN-016). |
| PN-006 | Bounded phrase regeneration (≤3–4 attempts/phrase) | IMPLEMENTED | INTEGRATED | VERIFIED | Same live run evidence chain as PN-005. |
| PN-007 | Long-form speaker consistency (SpeechBrain ECAPA) | IMPLEMENTED | INTEGRATED | VERIFIED | Speaker MATCH required in all PN-015/016 cases. |
| PN-008 | Measured audio mastering (loudness/TP/ducking/chapters) | IMPLEMENTED | INTEGRATED | VERIFIED | Measured mastering gates passed in all PN-015/016 cases. |
| PN-009 | Opt-in production narration gate (`STUDIO_STRICT_NARRATION_QA`) | IMPLEMENTED | INTEGRATED | VERIFIED | Exercised live in PN-015 smoke + daily production builds. |
| PN-010 | Acceptance matrix runner + smoke workflow (PR #538/#540) | IMPLEMENTED | INTEGRATED | VERIFIED | Recovered from PRs #538/#540; exercised live via runs 51082196103 & 51021699138. |
| PN-011 | Hindi Edge voice routing `hi-IN-MadhurNeural` (PR #541/#542) | IMPLEMENTED | INTEGRATED | VERIFIED | Recovered from PRs #541/#542; confirmed live via Shorts passes 51323896626 (HI) & 51346585358 (Hinglish). |
| PN-012 | Contextual prosody profile `TTS_PROSODY_PROFILE=contextual` (PR #543) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Recovered from PR #543. Production session pins flat `-6%/+0Hz` per D2. |
| PN-013 | Local Hindi Wav2Vec2 CTC secondary ASR (PR #544) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Recovered from PR #544 (`Harveenchadha/hindi_base_wav2vec2@c372b40`); bounded rescue wired under D9. |
| PN-014 | Whisper word timing bundles, 1500-word cap (PR #545) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Recovered from PR #545. Timing-bundle artifacts egress-blocked locally. |
| PN-015 | Repeated multilingual live acceptance 3×3 | IMPLEMENTED | INTEGRATED | VERIFIED | Run 51082196103 @ `6b322e7` SUCCESS (3 sequential repeats × en/hi/hinglish). |
| PN-016 | Full-duration 18-case narration matrix | IMPLEMENTED | INTEGRATED | VERIFIED | Run 51021699138 @ `59cf26a` SUCCESS (all 18 cases). |
| CI-001 | Devanagari font resolution in `code_video_character` | IMPLEMENTED | INTEGRATED | VERIFIED | PR #552 merged (`6b322e7`); validate run 51079924412 6/6 pass. |
| CI-002 | Daily Shorts / Doc / News phrase-QA & live build stability | PARTIAL | PARTIAL | NOT_STARTED | Updated through `4177758e`: PRs #560–#569, `#571` (`51564937858` **SUCCESS**), `#573` (`51568571051` **SUCCESS**), and `#574` (6/6 CI, `51569205527`) merged. Scheduled Daily News Short `51555523774` **SUCCESS** and Automatic private release `51557935855` **SUCCESS**. Scheduled General Shorts `51569346868` (on `a799b172`) failed at step 14 `Build Shorts video`: Hindi phrase QA `unresolved=[0,6,10,12,14,19]` `substitution:'पंछी'->'पंची'` (left untouched to avoid overlapping open PR #570 `D36`). Draft PR #572 left untouched. VERIFIED needs 3×3 consecutive real successes × all 3 pipelines × en/hi/hinglish. |
| CI-003 | Skip inventory of local suite (31 skips) | IMPLEMENTED | NOT_STARTED | NOT_STARTED | Categorized; env/opt-in skips tracked to P13. |
| RS-001 | Research + fact verification stage (P1) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Added credibility tiers, canonical URL deduplication, conservative numeric contradiction detection, and ISO Daily News freshness checks in `core/research_verification.py:build_research_verification_report` (`fact_check_complete` stays `False`). Live `gdelt=0`/thin-dossier resilience (Doc #271/#272) pending CI run. |
| SC-001 | Script/story stage (P2) | IMPLEMENTED | INTEGRATED | NOT_STARTED | PR #551 merged; Hinglish script-ratio failure observed in Doc #273 (51445378566). |
| VD-001 | Visual director + style bible + maps + graphics (P4) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Project-wide `core/visual_style_bible.py` integrated across BOTH `build_longform` AND `build_shorts` (General Shorts + Daily News, `vertical=True`), upgraded `core/graphic_scenes.py` & `core/map_scene.py`, Remotion `styleBible` tokens. 4 real H.264 MP4 demos rendered in `/tmp/studio_demos_v2/` (`decode_rc=0`, 0 black events, peak `-1.4 dB`) & keyframes visually inspected. Live narration+B-roll documentary run pending for `VERIFIED`. |
| AN-001 | Sandboxed dynamic animation (P5) | IMPLEMENTED | INTEGRATED | NOT_STARTED | PR #554 merged. Real Manim/Blender renders `BLOCKED` (not installed). |
| DF-001 | Docuframe integration (P6) | BLOCKED | BLOCKED | BLOCKED | Not installed; provision pinned version to unblock. |
| ED-001 | Audio-timed editing (P7) | IMPLEMENTED | INTEGRATED | NOT_STARTED | `core/edit_rhythm.py` + editor wiring merged in #551. |
| SD-001 | Sound design (P8) | IMPLEMENTED | INTEGRATED | NOT_STARTED | `core/sound_effects.py` + `core/documentary_audio_engine.py:create_chapter_music_bed` upgraded to duration-preserving triangular `acrossfade` chapter transitions (real FFmpeg verified: 12.000s target, 0.0000s drift, zero seam dropout). Full narration+music LUFS mix run pending for `VERIFIED`. |
| QC-001 | Multimodal QC + license manifest (P9) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Dynamic `font_licence` reporting (`core/asset_licensing.py`) fixed; honesty-first 100-point scorecard auto-written by `core/production_package.py:write_package` (unmeasured=0, 4 mandatory gates) and SHA-256 locked in `reproducibility_manifest.json`. Live multimodal CI pass pending. |
| RP-001 | Automatic scene correction, ≤3 retries (P10) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Narration repair verified via PN-016; segment-level corruption recovery verified with real FFmpeg (`tests/test_longform_segment_resume.py`). Live full-pipeline scene repair pending CI run for `VERIFIED`. |
| LF-001 | Long-form reliability (P11) | IMPLEMENTED | INTEGRATED | NOT_STARTED | SHA-256 segment caching & corruption-isolated resume verified with real FFmpeg (`tests/test_longform_segment_resume.py`). Full 5–30 min live kill/resume CI run pending for `VERIFIED`. |
| PB-001 | Packaging + authorized private publishing (P12) | IMPLEMENTED | INTEGRATED | NOT_STARTED | Added secret-free `reproducibility_manifest.json` emitted automatically by `core/production_package.py:write_package`. `production_privacy_status: private` enforced; YouTube OAuth `BLOCKED` pending owner config. |
| AC-001 | 15-case real acceptance matrix (P14) | NOT_STARTED | NOT_STARTED | NOT_STARTED | Depends on live CI keys & unchanged-commit runs. |
| AC-002 | Measured scorecard, target ≥95 (P15); unmeasured = 0 | IMPLEMENTED | INTEGRATED | NOT_STARTED | Integrated into `core/production_package.py:write_package` (unmeasured=0, `certified=False` when unmeasured); reference videos absent (`docs/REFERENCE_QUALITY_BENCHMARK.md`). |

## Completion — Baseline Denominator (32)

- **Implementation (≥ IMPLEMENTED):** **29 / 32** (90.6%)
- **Integration (≥ INTEGRATED):** **28 / 32** (87.5%)
- **Verification (`VERIFIED`, non-mocked live evidence):** **10 / 32** (31.3%)
- **Production Readiness (all mandatory gates + 15-case matrix + ≥95 scorecard):** **0% certified** (awaiting PR #564/566 review, reference videos, OAuth test channel, and live 15-case unchanged-commit matrix; PR #563 & #565 are merged)

## Separate `v2_mission_matrix` (does not alter 32-req baseline)

| ID | Deliverable | Status | Key Files |
|---|---|---|---|
| V2-VSB-001 | Project-wide visual style bible (6 themes, easing, fonts, cached textures) | INTEGRATED | `core/visual_style_bible.py`, `core/pipeline.py`, `tests/test_visual_style_bible.py` |
| V2-GFX-001 | Editorial graphic scenes (bar/line/area/donut/comparison/kpi/lower_third/timeline/evidence/chapter_title) + pixel QA fixes | INTEGRATED | `core/graphic_scenes.py`, `tests/test_graphic_scenes.py` |
| V2-MAP-001 | Natural Earth map alpha-composite, bbox-only polygon culling, and header collision fixes | INTEGRATED | `core/map_scene.py`, `tests/test_map_scene.py` |
| V2-REM-001 | Optional `styleBible` tokens + animated SVG line/area chart in Remotion `StudioMotion` | IMPLEMENTED | `src/code_video_remotion.py`, `motion_graphics/index.jsx` |
| V2-LIC-001 | Dynamic `metadata.get("font_licence")` reporting in asset licensing manifest | IMPLEMENTED | `core/asset_licensing.py` |
| V2-SCR-001 | 100-point honesty-first production scorecard (unmeasured=0, 4 independent mandatory gates) | IMPLEMENTED | `core/production_scorecard.py`, `tests/test_production_scorecard.py` |
| V2-DOC-001 | Honest reference-quality benchmark report + 4 demo MP4 render verifications | IMPLEMENTED | `docs/REFERENCE_QUALITY_BENCHMARK.md` |
| V2-SHB-001 | Shared `visual_style_bible` + vertical editorial graphic routing in `build_shorts` (General Shorts + Daily News) | INTEGRATED | `core/pipeline.py`, `tests/test_shorts_style_bible_integration.py` |
| V2-REP-001 | Secret-free `reproducibility_manifest.json` emitted by `production_package.write_package` | INTEGRATED | `core/production_package.py`, `tests/test_production_package_repro.py` |
| V2-LFR-001 | Real FFmpeg long-form segment kill/resume & corruption-isolation integration test | IMPLEMENTED | `tests/test_longform_segment_resume.py` |
| V2-DMO-001 | 4 real H.264 MP4 showcase demos (paper, dark economic, 9:16 news, science wave physics) verified via FFmpeg decode/blackdetect/volumedetect | IMPLEMENTED | `docs/REFERENCE_QUALITY_BENCHMARK.md` |
| V2-RSQ-001 | Research credibility tiers, URL deduplication, numeric contradiction & Daily News freshness checks | INTEGRATED | `core/research_verification.py`, `tests/test_research_quality_signals.py` |
| V2-QSV-001 | Opt-in Intel Iris Xe hardware encoder selection (`h264_qsv`/`auto` + safe `libx264` fallback) + setup guide | INTEGRATED | `core/ffmpeg_utils.py`, `core/editor_shorts.py`, `core/editor_longform.py`, `docs/LOCAL_INTEL_GPU_SETUP.md`, `tests/test_video_encoder.py` |
| V2-SCI-001 | Honest production scorecard auto-emitted by `production_package.write_package` & hashed in `reproducibility_manifest.json` | INTEGRATED | `core/production_package.py`, `tests/test_production_package_repro.py` |
| V2-NSP-001 | Unified `core/news_short_production.py` (`editorial_newsroom` style bible, honest scorecard, `video_encoder_args`; approved-media-only contract preserved) | VERIFIED | `core/news_short_production.py`, `tests/test_e2e_reviewed_news_render.py` (PR #565 `ffmpeg-smoke` run `51530832876`) |
| V2-SC-WIRE-001 | Post-render scorecard & reproducibility manifest refresh + real pipeline report paths (`qa/technical.json`, `audio_quality_report.json`, `edit_decision_list.json`) & strict `licenses.csv` gate | INTEGRATED | `core/production_package.py`, `core/pipeline.py`, `tests/test_production_package_repro.py` |
| V2-ANIM-36-001 | Validated 36-capability Animation Registry & non-executable declarative scene-spec contract validator (§12 & §13) | INTEGRATED | `core/animation_registry.py`, `tests/test_animation_registry.py` |
| V2-MAP-QA-001 | Map period-badge auto-fit/word-boundary wrap + `video_encoder_args` routing + Demo 5 (`demo5_geo_map_1080p.mp4`, visually inspected) | IMPLEMENTED | `core/map_scene.py`, `docs/REFERENCE_QUALITY_BENCHMARK.md` |
| V2-AUD-CH-001 | Duration-preserving crossfaded per-chapter music beds + stale EDL limitation fix (real FFmpeg verified: 12.000s, 0.0000s drift, zero dropout) | VERIFIED | `core/documentary_audio_engine.py`, `core/documentary_edl.py` |
| V2-ACM-15-001 | Honest 15-case Acceptance Matrix Report aggregator & CLI (§24 & §26; baseline: 0/15 executed, 0/15 certified) | IMPLEMENTED | `scripts/acceptance_matrix_report.py`, `tests/test_acceptance_matrix_report.py` |
| V2-RTR-SPEC-001 | Expose `validate_declarative_spec` on `src/code_video_router.py` backed by 36-capability registry | INTEGRATED | `src/code_video_router.py`, `core/animation_registry.py` |
| V2-HLTH-001 | Classified §22 blocker taxonomy diagnostics in `core/health.py` (`run.py doctor`: encoder, manim, blender, docuframe, remotion, cairosvg, 36-capability summary) | INTEGRATED | `core/health.py`, `tests/test_health_studio_blockers.py` |
| V2-SB-ANIM-001 | Storyboard beats emit validated canonical `animation_capability_id` from 36-capability registry (§10 & §13); rejects unknown explicit IDs | INTEGRATED | `core/documentary_storyboard.py`, `tests/test_storyboard_and_package_audit.py` |
| V2-PKG-AUDIT-001 | Honest 15-item §23 output-package completeness auditor (`audit_output_package`, `write_package_audit`) wired into `write_package` & Daily News | INTEGRATED | `core/production_package.py`, `core/news_short_production.py`, `tests/test_storyboard_and_package_audit.py` |
| V2-NSP-REPRO-001 | Daily News emits secret-free `reproducibility_manifest.json` and `package_audit.json` hashing actual render artifacts | INTEGRATED | `core/news_short_production.py`, `core/production_package.py` |
| V2-RUNBOOK-001 | Reproducible blocker resolution runbook for Docuframe/Manim/Blender/Remotion/OAuth/15-case matrix (§14 & §22) | IMPLEMENTED | `docs/BLOCKER_RESOLUTION_RUNBOOK.md` |
| V2-PROV-001 | Shared provider runtime: specs, authorization gate before cache, retry/backoff with classification, circuit breaker, run budgets, redaction, corrupt-cache eviction (unit-tested only; no production caller yet) | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_runtime.py` |
| V2-HF-001 | OpenHiggsfield adapter pinned to upstream b16a0ef: generated catalog (38 models), plan_request, submit/poll/download with magic-byte validation and provenance sidecars; post-submission failures never retried. Unit-tested against a fake platform only; no live paid run | IMPLEMENTED | `core/higgsfield_client.py`, `tests/test_higgsfield_client.py`, `config/providers/higgsfield_catalog.json`, `scripts/providers/extract_higgsfield_catalog.ts` |
| V2-SEO-001 | DataForSEO search-volume adapter pinned to open-seo 0c8af8d (India 2356, 20000 envelope+task checks, unmeasured is not zero, renormalized topic ranking, fail-closed cost cap). Unit-tested only; no paid request made | IMPLEMENTED | `core/seo_signals.py`, `tests/test_seo_signals.py` |
| V2-AUTH-PAID-001 | Paid generation (OpenHiggsfield) and paid search data (DataForSEO) are registered but disabled. User decision 2026-12-24: keep both disabled; no paid authorization granted | BLOCKED | `core/provider_runtime.py`, `core/seo_signals.py` |
| V2-LIC-VS-001 | VoiceStudio: DROPPED by user decision (2026-12-24). AGPL-3.0 upstream; default OmniVoice weights non-commercial; 0 of 94 registry entries commercial. No code vendored or installed. | DROPPED | — |
| V2-PKG-GATE-001 | Packaging runs only after a finished, probed video exists. Previously `write_package` ran before render in `build_shorts` and `build_longform`, so `package_audit.json` was written before `final.mp4` existed and never refreshed. Now `write_final_package` runs post-render, and the §23 audit accepts the rendered MP4 path. Narration timings are captured at the original call sites, because `build_longform` reassigns `timings` later. Unit-tested with real ffmpeg output; not yet exercised by a full production render | IMPLEMENTED | `core/production_package.py`, `core/pipeline.py`, `tests/test_final_package_gate.py`, `tests/test_shorts_style_bible_integration.py` |
| V2-DUP-QUEUE-001 | Queued topics whose generated script title repeats earlier work are checked before build. Each duplicate is recorded as skipped_duplicate and the next eligible queued topic is tried, bounded to 3 scripts. Previously only fresh topics were checked. Unit-tested; 3 of 4 new tests fail on the pre-change code. Not yet exercised by a live run | IMPLEMENTED | `run_daily.py`, `tests/test_daily_production_outcome.py` |
| V2-MANIM-001 | Manim 0.19.0. Earlier BLOCKED was a sandbox limit. CI renderer-provisioning run 51633870260 (da70287, via #580) renders a fixture scene and decode-checks it. Fixture only; not yet live-verified in a full pipeline | INTEGRATED | `src/code_video_manim.py`, `scripts/ci/renderer_smoke.py`, `.github/workflows/renderer-provisioning.yml` |
| V2-BLENDER-001 | Blender Python. Earlier BLOCKED was a sandbox limit. CI run 51633870260 renders 8 frames of a keyframed cube and decode-checks the MP4. Fixture only; not yet live-verified in a full pipeline | INTEGRATED | `src/code_video_blender.py`, `src/production_v2/blender_orbit.py`, `scripts/ci/renderer_smoke.py` |
| V2-EXEC-001 | Execution profiles (LOCAL_CPU default, LOCAL_GPU, FREE_CLOUD, AUTHORIZED_PAID). A paid provider is reachable only when AUTHORIZED_PAID is requested explicitly. Unit-tested | IMPLEMENTED | `core/execution_profiles.py`, `tests/test_execution_profiles.py` |
| V2-REG-001 | Approved external-service registry (API-001): validates service id, env-var names only, https endpoints, terms review, permitted use. Seed lists DataForSEO and OpenHiggsfield, both paid and disabled. Terms not verified; OpenHiggsfield endpoint not pinned | IMPLEMENTED | `core/service_registry.py`, `config/providers/approved_services.json`, `tests/test_service_registry.py` |
| V2-RAE-001 | Reverse API Engineer (MIT, pinned 0.19.0 at 6330142) assessed: wheel installs from PyPI and runs `--json-schema-version`. Engineering-time tool only; not integrated, not in the production path | NOT_STARTED | — |
| V2-SEO-WIRE-001 | SEO editorial ranking wired into topic selection, opt-in via `STUDIO_TOPIC_RANKING=seo_editorial`. Default `file_order` unchanged. Editorial signals only, no paid call; ties keep file order; duplicate check still runs. Unit-tested, not yet exercised by a live run | IMPLEMENTED | `core/topics.py`, `core/seo_signals.py`, `tests/test_topic_ranking.py` |
| V2-DEDUP-001 | Provider runtime single-flight deduplication: concurrent identical requests share one in-flight call. Joined calls charge no budget. Failures are shared. Authorization gates still apply. Sequential repeats are not coalesced; the artifact cache owns reuse. Unit-tested with threads; the join window uses a 0.3 s pause, so it is not a deterministic proof | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_dedupe.py` |
| V3-A-API-002 | Offline API contract inspection: `sanitize_har` removes credentials, cookies and secret-looking query values; response bodies kept as shape only; endpoint inventory. Works on any HAR. Unit-tested against a fake capture containing secrets | IMPLEMENTED | `core/api_contracts.py`, `tests/test_api_contracts.py` |
| V3-A-API-004 | Response schema validation: fail-closed validator for the JSON-Schema subset providers use. Unknown keywords rejected; bool is not an integer. Breach raises InvalidOutput and is not retried | IMPLEMENTED | `core/api_contracts.py`, `tests/test_api_contracts.py` |
| V3-A-API-010 | Contract-change detection: value-free shape fingerprint, added/removed/retyped report. No production contract is recorded against a live provider yet | IMPLEMENTED | `core/api_contracts.py`, `tests/test_api_contracts.py` |
| V3-A-API-011 | Credential protection in captures: auth/cookie/token/key headers and secret query values redacted; URL userinfo stripped; response values never stored | IMPLEMENTED | `core/api_contracts.py`, `tests/test_api_contracts.py` |
| V3-A-RAE-001 | Reverse API Engineer optional probe: not_installed / broken / version_mismatch / ready against pinned 0.19.0 (schema 1). Verified `ready` against the PyPI wheel in an isolated venv. Tests enforce no production import and no requirements pin | IMPLEMENTED | `core/rae_probe.py`, `tests/test_rae_probe.py` |
| V3-A-API-003 | Reviewed client generation: not started. Requires an authorized target API and a review step before any generated code is used | NOT_STARTED | — |
| V3-A-API-005 | API health monitoring: availability() reports ready / not_authorized / missing_configuration / circuit_open. Regression fix: reporting read a stale OPEN state after the reset timeout; it now uses a read-only would_allow() and never consumes the recovery probe. Tests in tests/test_provider_api_regressions.py | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_api_regressions.py` |
| V3-A-API-006 | Provider failover: call_first skips an open or unauthorized provider and serves from the next capable one; all-unavailable reports every reason. End-to-end tests through call() | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_api_regressions.py` |
| V3-A-API-007 | Rate-limit handling: RateLimited retry_after is honored before retry; retries bounded by max_attempts. End-to-end tests | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_api_regressions.py` |
| V3-A-API-008 | Response caching: artifact cache hits skip the operation, corrupt entries are evicted, authorization is checked before cache lookup. Covered by existing runtime tests | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_runtime.py` |
| V3-A-API-009 | Circuit-breaker recovery: half-open probe after reset timeout closes the circuit on success and reopens it on failure; a single probe at a time. End-to-end tests | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_api_regressions.py` |
| V3-A-API-012 | Data provenance: CallResult carries provider, version, signature and cache provenance; secrets are never recorded. Covered by existing runtime tests | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_runtime.py` |
| V3-A-API-013 | Shared pipeline integration: NOT STARTED. The runtime is used by the Higgsfield and SEO adapters only. The production pipelines (narration, visuals, research) do not route through it yet | NOT_STARTED | — |
| V3-A-API-015 | Provider diagnostics: write_diagnostics records redacted attempt and availability events. Covered by existing runtime tests | IMPLEMENTED | `core/provider_runtime.py`, `tests/test_provider_runtime.py` |
| V3-A-AUDIT-001 | Phase 0 audit, make_shorts: BLOCKED. Failing step 'Build Shorts video' in make_shorts.yml; repeated failures on arena/ac2f4408 (12:04, 10:49, 10:34, 10:18, 09:58, 09:22, 09:12, 08:41 UTC) and on main (scheduled 10:50 and 08:04 UTC, both before the 6987978 merge). Job logs and the run artifact are on the blocked blob host, so the cause is not diagnosed. No rerun until a diagnosis exists | BLOCKED | `docs/engineering_ledger.json` |
| V3-B-VS-001 | VoiceStudio narration adapter: DROPPED by user decision | DROPPED | — |
| V3-B-NUM-001 | Spoken forms for numbers, years, decimals, percentages (English). Unit-tested (15). NOT wired into narration: wiring needs live verification first | IMPLEMENTED | `core/spoken_numbers.py`, `tests/test_spoken_numbers.py` |
| V3-B-AUDIT-001 | Batch B audit of existing narration. Historically verified via PN-015/PN-016: independent ASR, bounded phrase repair, speaker match, two-pass mastering. Confirmed gap: no English number/date/acronym normalisation before synthesis. Suspected gap: English acronyms not expanded. Live TTS and ASR not verifiable in this sandbox | IN_PROGRESS | `core/voice.py`, `core/production_speech.py`, `src/narration_production_gate.py`, `src/narration_phrase_qa.py`, `core/audio_quality.py` |
| V3-B-CI-001 | Main validate run 51641220613 (23a6cf2) success. PR #581 CI 51639028448 success on six jobs. #580 and #581 merged on the remote by ay23-byte | VERIFIED | — |
| V3-B-QA-001 | Narration QA rejection classified as 'narration quality gate' (was 'invalid script'). Still non-retryable. Unit-tested; suite 2898 passed | IMPLEMENTED | `core/recovery.py`, `tests/test_build_recovery.py` |
| V3-B-QA-002 | Confirmed narration defects in the failing long-form log: STS acronym read as 'stets'; phrase truncated after 'Ha' (Chatterbox forced EOS); phrase 55 token unexplained. Not fixed; needs live verification | NOT_STARTED | `src/narration_phrase_qa.py`, `src/narration_production_gate.py`, `core/voice.py` |

Notes (2026-12-24): The phrase "84-item repair list" does not occur in `docs/PHASE_1_6_EXECUTION_STATUS.md`, `docs/REMAINING_WORK_AUDIT.md`, or either ledger file; it was not found in the repository. The ledger's `handoff` and `branch`/`baseline_commit` fields describe an earlier branch (`arena/6e6115bb`, `4177758e`); the session branch is `arena/3e4242c0` at `916bf4c`. Both are recorded here and neither has been rewritten.
