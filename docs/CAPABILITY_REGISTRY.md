# Capability registry (audit 01, 2026-12-26)

Status vocabulary — assigned only from the evidence in the "Execution evidence"
column. A module existing, or a test existing, is never by itself VERIFIED.

| Status | Meaning |
| --- | --- |
| VERIFIED | A production entry point reaches it and a run in this repository produced the intended output. |
| PARTIAL | Wired and partly proven, but at least one intended stage or pipeline is unproven. |
| BROKEN | Wired into a production path that cannot currently complete. |
| BLOCKED | Cannot proceed without an external decision, credential or host the operator controls. |
| NOT IMPLEMENTED | No implementation exists. |
| ORPHANED | Implemented and tested, but no production caller invokes it. |

Pipelines: **NS** = Daily News Shorts, **GS** = General Shorts, **LD** = Long-form Documentary.

## Pipelines

| Capability | Implementation | Production entry point | Pipelines | Dependencies | Tests | Execution evidence | Status | Remaining defects |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Shorts build → render → QA | `core/pipeline.py:build_shorts`, `core/editor_shorts.py`, `core/render_join.py` | `run.py shorts`, `run_daily.py`, `make_shorts.yml` | GS, NS | ffmpeg, edge-tts | 3050-test suite; `tests/test_e2e_shorts_render.py` (real ffmpeg) | Local e2e render reproduced in-sandbox (1080x1920/30fps/h264+aac). CI: 12 successes / 91 runs; live Hindi build 51987544626 passed end to end on the fixed head | **PARTIAL** | The narration-stage blocker (run 51935037411) is repaired and confirmed by that green run, which explains the 5 consecutive scheduled failures since 2026-12-21. Held at PARTIAL because only an explicit-topic dispatch has been observed green; one scheduled run must pass before VERIFIED. |
| Documentary research → script | `core/script_engine.py:generate_longform_script`, `core/documentary_research_engine.py`, `core/documentary_claim_ledger.py` | `run.py long`, `make_longform.yml` step "Build long-form video" | LD | Gemini, GDELT, requests | `tests/test_script_engine.py`, `tests/test_documentary_research_engine.py`, `tests/test_claim_integrity.py` | CI was 0 successes / 32 runs, run 51954556764 rejecting with "only 5 complete source records; need at least 8". **Now passes**: dispatch 51985356420 (no curated leads, minutes=5) cleared the research gate with `0 claim-integrity errors recorded`, and dispatch 51986609495 (18 min, production shape) cleared research *and* structure and reached the audio stage — deeper than any of the 32 prior attempts | **VERIFIED (repaired and confirmed in CI)** | RC-1 (derived publisher) and RC-3 (orphaned-claim exclusion) repaired with regression tests. The research-stage blocker is gone; documentary runs now fail later, at narration QA (RC-10). |
| Documentary render | `core/editor_longform.py`, `core/documentary_finishing.py`, `core/cinematic_renderer.py` | `make_longform.yml` | LD | ffmpeg | `tests/test_longform_*.py`, `longform-acceptance.yml` | `Long-form acceptance` 5/5 success (fixture render, not a research-derived script). Live dispatch 51986609495 reached the audio stage of an 18-minute research-derived documentary (~2h45m) and failed in `Independent narration phrase QA`, before render | **PARTIAL — blocker moved to narration QA** | Still never rendered a full research-derived documentary end to end, but no longer because of research: the current blocker is RC-10, spoken-number canonicalization merging distinct numbers (`num79`/`num1960` for "fifteen, nineteen forty-five" vs "15, 1945"). Diagnosed with an offline reproduction; deliberately **not** patched — my attempt traded one wrong merge for another, and a correct fix needs punctuation-delimited number groups in a tokenizer shared with code-video sync QA. |
| News Short autonomous build | `core/news_auto.py`, `core/news_short_production.py`, `daily-news-auto-short.yml` | `daily-news-auto-short.yml` (02:45, 13:45 UTC) | NS | requests, Gemini, edge-tts | `tests/test_news_*.py`, `news-collect-minimal-env` CI job | CI: 12 successes / 14 runs; 9 scheduled successes | **VERIFIED** (build) | 2 failures: frozen-segment technical QA and one audio QA FAIL. Scheduled trigger fires ~6 h late (see Operations). |
| News research queue | `core/news_research.py`, `daily-news-shorts.yml` | `daily-news-shorts.yml` | NS | GDELT (keyless) | `tests/test_news_research.py` | CI: **11/11 success**, latest 2026-12-26 on schedule | **VERIFIED** | None observed. |
| Private release (news) | `core/news_private_release.py`, `automatic-private-release.yml` | `workflow_run` from news build | NS | YouTube OAuth | `tests/test_automatic_private_release.py` | Mostly `skipped` (40/53) — by design, gated on a reviewed artifact | **PARTIAL** | Run 51947701045-era annotation: "Expected exactly one review package in the source artifacts, found 0" when the upstream build failed. Gate is fail-closed and correct; it inherits the build failure. |

## Shared stages

| Capability | Implementation | Entry point | Pipelines | Tests | Evidence | Status | Remaining defects |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Checkpoint / resume | `core/jobs.py`, `core/recovery.py` | every build stage | NS, GS, LD | `tests/test_build_recovery.py`, `tests/test_recovery_failure_report.py` | `checkpoint.json` with per-stage hashes present in CI artifacts | **VERIFIED** | None observed. |
| Technical QA | `core/quality.py` | post-render | NS, GS, LD | `tests/test_quality*.py` | Blocks produce precise annotations (run 51925957357) | **VERIFIED** | Correctly fails closed; see editing-defect QA for false positives. |
| Editing-defect QA | `core/editing_defect_qa.py` | `core/pipeline.py` (stage after QA), `scripts/verify_rendered_media.py` | NS, GS, LD | `tests/test_editing_defect_qa.py` incl. cut-pattern fixture | Declared PASS/FAIL in CI artifacts; `phase8-acceptance.yml` 0/11 success | **PARTIAL** | Cut-vs-flash ambiguity is an admitted blind spot: a real 1-frame flash at a shot boundary is indistinguishable without shot-boundary data (declared in `docs/engineering_ledger.md`). `scene_timing.json` is already written by the renderer and could supply it — not yet consumed by the scanner. |
| Narration phrase QA (independent ASR) | `src/narration_phrase_qa.py`, `src/narration_production_gate.py` | narration stage | NS, GS, LD | tests/test_narration_phrase_qa.py, tests/test_narration_secondary_asr.py, tests/test_narration_production_gate.py | CI run 51935037411 blocked GS builds; repaired and **verified green by live Hindi run 51987544626** (`repair_status: PASS`, `unresolved_phrase_indices: []`, 21 phrases, `speaker_status: MATCH`) | **VERIFIED via dispatch; PARTIAL pending a scheduled run** | Two-layer root cause; my first diagnosis was wrong twice, recorded in audit RC-5. Decisive gap: `bounded_rescue` confirms a near-miss only when the independent transcript is verbatim (WER=0, no edits) — right for single-decoder mishearings (run 51320367770) but structurally unable to cover a systematic orthographic convention both Hindi recognizers share, so phrases [8]/[16] could never be rescued despite already sitting inside the `len(edits) <= 2` bound. Repaired by attesting three same-lexeme loanword nukta variants (`फ़ील्ड`, `बर्फ़`, `पॉज़िटिव`) per the file's own `ख़ास→खास` convention, while `राज़`/`राज` and `क़मर`/`कमर` stay unseeded and REVIEW (asserted). Secondary: `word_boundary_v1` is all-or-nothing per phrase, so one unattested variant disabled boundary reconciliation phrase-wide and the traceback invented `extra` edits; added `local_word_boundary_v2` with the standalone-`ने` guard. Residual by decision: phrase [12] (`अणु फ़ील्ड` → joined token `अनुफीड`) stays REVIEW because collapsing it needs the forbidden global concatenation. |
| Release gate / certification | `core/release_gate.py`, `core/release_certification.py` | every upload path | NS, GS, LD | `tests/test_release_certification_smoke.py` | Fail-closed refusal observed and correct | **VERIFIED** | None. |
| Protected-surface manifest | `scripts/audit/generate_protected_manifest.py`, `tests/test_protected_workflow_manifest.py` | `validate.yml` unit-tests | all | 12 tests + 71 subtests | Was failing PRs with no remediation path (run 51961930954) | **PARTIAL → repaired** | Regenerator fired only on 4 hardcoded stale branches; now also `main` + `workflow_dispatch(branch=)`. Guards now report the full drift list and the exact command. |

## External repository integrations

| # | Upstream | License | Our adapter | Runtime caller | Evidence | Status | Remaining defects |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `moiensaboohi/docuframe` @ `b984cd46` | (audited upstream) | `src/code_video_docuframe*.py` | unified controller `ENGINE_DOCUFRAME` | `docuframe-acceptance.yml` 6/6 success (latest 2026-12-25) | **VERIFIED** | Not on the scheduled GS/LD paths; acceptance only. |
| 2 | `OpenTalker/SadTalker` @ `ede53c59` | research code, non-commercial lean | `core/presenter.py` | `core/pipeline.py` under `PRESENTER_ENABLED=1` | Provisioning provenance only; no GPU inference evidence | **BLOCKED** | Requires a GPU host the operator controls. Fail-closed by design. |
| 3 | `wide-trace/open-higgsfield` @ `b16a0efe` | hosted paid API | `core/higgsfield_client.py` | **none** | `tests/test_higgsfield_client.py` only | **ORPHANED (intentional)** | No production module imports the client, so the documented budget/circuit-breaker protections are never exercised in production. Paid use is withheld by operator decision — correct, but the "routes through `provider_runtime`" claim is not currently wired. |
| 4 | `Lightricks/LTX-Video` (OpenVINO) | model licences vary | `core/openvino_video.py` | `core/images.py`, `core/asset_studio.py` | **zero** successful executions | **BLOCKED** | Needs the self-hosted Intel Iris Xe runner online. |
| 5 | `kalil0321/reverse-api-engineer` @ `6330142` | MIT | `core/rae_probe.py` | **none** | `tests/test_rae_probe.py` | **ORPHANED** | Probe has no caller — not even `run.py doctor`. Ledger records `V2-RAE-001` as NOT_STARTED while the probe exists; reconciled in this audit. By design it must stay out of the production path (`IsolationTests` enforces this). |
| 6 | open-seo (DataForSEO contract) @ `0c8af8d2` | paid metered API | `core/seo_signals.py` | opt-in `STUDIO_TOPIC_RANKING=seo_editorial` via `core/topics.py` | unit tests only | **BLOCKED** | Disabled by operator decision (2026-12-24); no paid authorization granted. Correctly refuses under the cost cap. |
| 7 | VoiceStudio | **AGPL-3.0**; default OmniVoice weights non-commercial; 0/94 registry entries commercial | — | — | no code in repository | **NOT IMPLEMENTED (dropped)** | Dropped by operator decision on licensing grounds. No vendored code, so no licence exposure. |

## Implemented but unreachable from production (audit 01 finding)

AST + textual reachability scan over 309 production modules (`core`, `src`,
`scripts`, `pages`, `tools`, plus workflow YAML): these have **zero non-test,
non-self referrers**. `pages/*.py` are excluded from this list because
Streamlit loads them by filename convention.

| Module | Consequence |
| --- | --- |
| `core/service_registry.py` | The "approved external services" registry (V2-REG-001) is never consulted at runtime. The paid-service policy is enforced only by `tests/test_zero_paid_provider_policy.py` and workflow env defaults, not by the registry code. |
| `core/execution_profiles.py` | `LOCAL_CPU`/`LOCAL_GPU`/`FREE_CLOUD`/`AUTHORIZED_PAID` profiles (V2-EXEC-001) gate nothing at runtime; the claim "a paid provider is reachable only when AUTHORIZED_PAID is requested explicitly" holds today because no caller can reach a paid provider, not because the profile enforces it. |
| `core/higgsfield_client.py` | See integration 3. |
| `core/api_contracts.py` | Contract definitions with no consumer. |
| `core/cinematic_renderer.py` | Documented in `docs/CINEMATIC_RENDERER.md`; no production caller (the active renderer is `core/editor_longform.py` + `core/render_join.py`). |
| `core/muapi_video.py` | `docs/MUAPI_AI_BROLL.md` path; no caller, and `test_zero_paid_provider_policy.py` asserts its direct entry is blocked by default. |
| `core/rae_probe.py` | See integration 5. |
| `src/code_video_tts_events.py` | Implemented, not wired. |
| `scripts/acceptance_matrix_report.py`, `build_review_dashboard.py`, `certify_studio_release.py`, `create_voice_audition.py`, `release_news_private_artifact.py`, `restore_drill.py` | CLI entry points invoked by no workflow and no other script; reachable only by hand. |
| `tools/live_narration_acceptance.py` | Acceptance tool with no workflow caller. |

`src/motion_asset_import.py` now has a live caller through `core/vecteezy_imports.py` for project-scoped Vecteezy exports. Other motion providers and live Vecteezy API discovery remain unverified.

These are recorded rather than deleted: several are deliberate safety or
diagnostic surfaces, and removing them would destroy reviewed work. Each needs
an explicit decision to **wire** or **retire**, tracked in the ledger.
