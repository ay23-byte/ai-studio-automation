# Engineering Ledger — Autonomous Production Studio Mission

Single persistent ledger for the master engineering mission. Machine-readable twin:
`docs/engineering_ledger.json`. Status vocabulary: `NOT_STARTED`, `PARTIAL`,
`IMPLEMENTED`, `INTEGRATED`, `VERIFIED`, `BLOCKED`. Rules: no skip counts as a pass;
mocked/unit evidence never upgrades VERIFIED; gates are never relaxed to obtain green
CI; every VERIFIED entry links a genuine non-mocked run with commit SHA + config/evidence.

Baseline: `main` at `b2c3b6d` (PR #551 merged 2026-12-22T13:54:26Z, head `59cf26a`,
32 checks pass / 0 fail). Branch: `arena/ac2f4408-ai-studio-automation`.
Local full suite on `b2c3b6d`: **2,603 passed, 31 skipped** (log outside repo).

## Capability audit (measured 2026-12-22)

| Capability | State |
|---|---|
| Repo read/write, branch/PR, shell, CI logs (API) | Available |
| Artifact/log downloads from `*.blob.core.windows.net` | Blocked by sandbox egress (EOF) — use run annotations/API |
| GPU | None (2 CPUs, 4 GB RAM, 20 GB disk) |
| Network | GitHub/npm/PyPI available; YouTube OAuth not configured locally |
| FFmpeg / ffprobe | 7.0.2 static / 5.2.0 CI-locked npm — available |
| Manim, Blender, Docuframe | Not installed (BLOCKED pending provisioning; sandbox path is audit route) |
| Credentials | Names only recorded: local `GH_TOKEN`, `GITHUB_TOKEN`; 20 CI secret names in workflows. Values never recorded. YouTube OAuth/test channel: BLOCKED pending owner configuration. |

## Requirements

Schema per row: id, title, implementation, integration, verification, evidence/blockers.

| ID | Title | Impl | Integ | Verif | Evidence / blocker |
|---|---|---|---|---|---|
| PN-001 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-002 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-003 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-004 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-005 | Independent narration phrase inspection (local Whisper, zero-edit) | IMPLEMENTED | INTEGRATED | VERIFIED | `docs/NARRATION_PHRASE_QA.md`. Run-level evidence: PN-015 run 51082196103 + PN-016 run 51021699138 (strict phrase QA mandatory in all cases). Per-file artifact inspection egress-blocked from sandbox. |
| PN-006 | Bounded phrase regeneration (≤3–4 attempts/phrase, fixed voice/text) | IMPLEMENTED | INTEGRATED | VERIFIED | `docs/NARRATION_PHRASE_REPAIR.md`, `src/narration_production_gate.py`. Same run evidence chain as PN-005. |
| PN-007 | Long-form speaker consistency (SpeechBrain ECAPA) | IMPLEMENTED | INTEGRATED | VERIFIED | `docs/NARRATION_SPEAKER_QA.md`. Speaker MATCH required in all PN-015/016 cases. |
| PN-008 | Measured audio mastering (loudness/TP/ducking/chapters) | IMPLEMENTED | INTEGRATED | VERIFIED | `docs/NARRATION_MASTERING.md`. Measured mastering gates passed in all PN-015/016 cases. |
| PN-009 | Opt-in production narration gate (`STUDIO_STRICT_NARRATION_QA`) | IMPLEMENTED | INTEGRATED | VERIFIED | `docs/NARRATION_PRODUCTION_GATE.md`, `src/narration_production_gate.py`. Gate exercised live in PN-015 smoke + daily production builds. |
| PN-010 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-011 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-012 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-013 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-014 | Undefined in repository | NOT_STARTED | NOT_STARTED | NOT_STARTED | No definition in repo docs or git history (searched); owner must supply original definition — not invented. |
| PN-015 | Repeated multilingual live acceptance: 3 sequential fresh runs × en/hi/hinglish, strict lexical+speaker+mastering gates (`tools/repeated_narration_smoke.py`) | IMPLEMENTED | INTEGRATED | VERIFIED | Run [51082196103](https://github.com/ay23-byte/ai-studio-automation/actions/runs/51082196103) @ main `6b322e7` SUCCESS: job conclusion success; artifacts `narration-live-smoke-repeat-1/2/3` (16.4/16.8/18.9 MB real audio) + aggregate preserved. All 3 repeats × 3 languages passed strict gates. |
| PN-016 | Full-duration matrix en/hi/hinglish × 1/5/10/15/20/30 min; duration 90–110%, immutable hashes, lexical QA, ECAPA speaker, mastering (−14 LUFS family, true peak ≤ −1 dBTP) | IMPLEMENTED | INTEGRATED | VERIFIED | Run [51021699138](https://github.com/ay23-byte/ai-studio-automation/actions/runs/51021699138) on `59cf26a`: SUCCESS, all 18 cases + aggregate. Repo ledger text stale ("REAL MATRIX PENDING"). Pending: main-head re-confirm dispatch. |
| CI-001 | Devanagari font resolution in code-video character renderer (bare system names fail without system fonts) | IMPLEMENTED | INTEGRATED | VERIFIED | PR #552 merged (main `6b322e7`). Validate run 51079924412 @`6824a54`: 6/6 pass incl. unit-tests 9m48s (Devanagari render test now executes, no longer skips). Main validate 51082177225 success. Local pre-merge: 21 passed in `test_code_video_character.py`. |
| CI-002 | Daily Shorts phrase-QA failure: run 51036571971 (`make_shorts.yml`, head `bc6d692`) "unresolved=[0,1,2,3]" | PARTIAL | PARTIAL | NOT_STARTED | Same workflow failed 2026-12-19 and 2026-12-15; most days pass. Same-day matrix on `59cf26a` passed all 18. Artifact download egress-blocked; annotation evidence only. Probe run [51082201267](https://github.com/ay23-byte/ai-studio-automation/actions/runs/51082201267) dispatched on main `6b322e7` with schedule defaults — "Build Shorts video" step started 14:32:11Z; **Root cause found:** probe run 51082201267 FAILED with the same signature — phrase QA unresolved=[0,1,2,3,4,5] (all phrases). Architecture defect: `production_session` hard-required Chatterbox for every language, while the live-verified configurations (PN-015/PN-016) are English=Chatterbox, Hindi/Hinglish=qualified Edge Madhur. Daily builds default to Hinglish → Chatterbox Hinglish → Qwen strict QA rejects every phrase (stochastically passes on English-dominant scripts, explaining intermittent successes). Provider/subprocess timeout hypotheses refuted by audit. **Fix (PR #557, merged):** per-language qualified routing in `core/production_speech.py` (identical strict lexical/speaker/mastering evidence; session pins qualified voice + policies like the acceptance matrix) + conditional engine env in make_shorts/daily-news/make_longform workflows. **Post-merge live probe:** PR #557 merged (main `28cab39`, validate green incl. real Hindi/Hinglish production-speech). Default-Hinglish `make_shorts` probe run [51127306587](https://github.com/ay23-byte/ai-studio-automation/actions/runs/51127306587) on main FAILED: phrase QA `unresolved=[0,1,2,3,4,5]` on all candidates — routing correct, defect is downstream. **Refined root cause:** the qualified envelope (PN-015/PN-016) was only ever verified on pure-language sentences (matrix corpus + dict-covered single topic words; `sentence_chunks=True` + `hinglish_phrases` span splits). Production uses `_paced_chunks` (≤220 chars, sentence-level language switches) while the script prompt mandates within-sentence Hinglish mixing (30–45% each script). A Latin span decoded inside a Devanagari chunk (auto Qwen), or any Latin word in a Hindi programme (forced-Hindi Qwen), returns transliterated and fails every bounded repair candidate identically. **Fix (this PR):** (1) `_paced_chunks` post-splits Edge Indic chunks into maximal same-script runs (join-preserving; authored pauses stay on the break piece; clause-final आप isolated like the matrix rule) — Chatterbox/English unchanged; (2) Qwen decode routed per phrase script (Latin-only → declared English; Hindi Devanagari → declared Hindi as before; Hinglish Devanagari → auto as matrix-proven) via an allowlisted per-request worker language — branch probe run [51134793561](https://github.com/ay23-byte/ai-studio-automation/actions/runs/51134793561) on step-2 code proved auto still transliterates a one-word span (`expected='car' observed='कार'`, unresolved=[1] after phrase 0 passed); branch probe [51146374279](https://github.com/ay23-byte/ai-studio-automation/actions/runs/51146374279) then showed Latin final-consonant mishears (whip→With/whipped, Drop→draw) and a की→कि boundary miss after a three-word English span — fixed by loanword spoken-form respelling in `_synth_edge` (existing `_chatterbox_spoken_text` plan plus whip/drop entries; authored and expected text unchanged) and by generalizing previous-phrase context decode to any accepted predecessor (token-arithmetic segmentation, fail-closed); (3) gate failure now names the first unresolved phrases' expected vs observed transcripts (bounded, up to 3 samples) so CI annotations carry the evidence. Verification pending: branch probes on this head, merge, post-merge main probe. Never weaken QA gate. |
| CI-003 | Skip inventory of local suite (31 skips categorized) | IMPLEMENTED | NOT_STARTED | NOT_STARTED | 1 font defect (CI-001) · 5 cairosvg/libcairo env · 2 espeak env · 2 Remotion env · 18 real-animation opt-in · 4 explicit live/expensive opt-ins. Env skips tracked to P13. |
| RS-001 | Research + fact verification stage (P1) | PARTIAL | NOT_STARTED | NOT_STARTED | News collector + source adapters exist (CI `news-collect-minimal-env` green). Fact-check gate audit pending. |
| SC-001 | Script/story stage (P2): prompts, QA limits, delivery cues, project details | IMPLEMENTED | INTEGRATED | NOT_STARTED | PR #551 merged; local suites green (2,603 passed). Live end-to-end verification pending P14. |
| VD-001 | Visual director (P4) | PARTIAL | PARTIAL | NOT_STARTED | Graphic scenes, maps (`core/map_scene.py`), parallax (`core/parallax.py`) integrated in editors via #551. Director-logic audit pending. |
| AN-001 | Sandboxed dynamic animation (P5), adversarial tests | IMPLEMENTED | INTEGRATED | NOT_STARTED | Correction: sandbox is `src/code_video_isolation.py` (env allowlist, timeout group-kill, exclusive scene file) + fixed-entry router CLI for Manim/Blender (`src/code_video_router.py`); strictly validated numeric specs only — no generated code executed anywhere. Invoked via `code_video_sequence.render_routed`. This PR adds POSIX rlimits (CPU/file-size, address-space for native) at the single bounded-command choke point + adversarial tests (real FSIZE/memory kills, router env-strip proof, spec-injection rejection). Local: isolation/manim/blender 24 passed; router/sequence/animation suites 52 passed. Blockers: real Manim/Blender renders not installed (BLOCKED); SVG backend in-process (`cairosvg unsafe=False`); network-namespace isolation not claimed — unnecessary by design (no generated code), not simulated. |
| DF-001 | Docuframe integration (P6) | BLOCKED | BLOCKED | BLOCKED | Not installed. Unblock: provision pinned version, inspect actual version/features only. |
| ED-001 | Audio-timed editing (P7): word clock, cuts, holds, pauses | IMPLEMENTED | INTEGRATED | NOT_STARTED | `core/edit_rhythm.py` + editor wiring merged in #551; local tests green. Live timing verification pending. |
| SD-001 | Sound design (P8): synthesised SFX cues in EDL | IMPLEMENTED | INTEGRATED | NOT_STARTED | `core/sound_effects.py` + EDL cues merged in #551; local tests green. |
| QC-001 | Multimodal QC (P9) incl. per-asset license manifest | PARTIAL | NOT_STARTED | NOT_STARTED | `content_qa.py`, `visual_integrity.py` exist; multimodal + license-manifest audit pending. |
| RP-001 | Automatic scene correction, ≤3 retries/component (P10) | PARTIAL | PARTIAL | NOT_STARTED | Narration phrase repair exists and is gate-verified (PN-016). Scene-level correction loop audit pending. |
| LF-001 | Long-form reliability: chaptered/checkpointed/resumable >5 min (P11) | PARTIAL | PARTIAL | NOT_STARTED | `five_minute` CI jobs pass (×3 langs). Real kill/resume test not yet demonstrated. |
| PB-001 | Packaging + authorized publishing (P12): package, private/unlisted default, idempotency, receipt | PARTIAL | NOT_STARTED | NOT_STARTED | `core/production_package.py` merged (#551). Publishing receipt + idempotency audit pending; YouTube OAuth BLOCKED (owner config). |
| AC-001 | 15-case real acceptance matrix (P14) | NOT_STARTED | NOT_STARTED | NOT_STARTED | Depends on P1–P13 evidence. |
| AC-002 | Measured scorecard, target ≥95 (P15); unmeasured = 0 | NOT_STARTED | NOT_STARTED | NOT_STARTED | Depends on AC-001 measurements. |

Denominator: **32** requirements (PN-001..016 = 16, CI-001..003 = 3, RS/SC/VD/AN/DF/ED/SD/QC/RP/LF/PB = 11, AC-001/002 = 2). Correction: earlier denominator of 31 was a miscount (16+3+11+2=32).

## Completion (numerator / denominator)

- ≥ IMPLEMENTED: **13 / 32** (PN-005..009, PN-015, PN-016, CI-001, CI-003, SC-001, ED-001, SD-001, AN-001)
- ≥ INTEGRATED: **12 / 32** (PN-005..009, PN-015, PN-016, CI-001, SC-001, ED-001, SD-001, AN-001)
- VERIFIED: **8 / 32** (PN-005..009 via runs 51082196103 + 51021699138; PN-015 run 51082196103 @`6b322e7`; PN-016 at `59cf26a`, run 51021699138; CI-001 at `6824a54`, PR #552 / run 51079924412)

## Handoff

- **Objective:** integrated autonomous studio topic→authorized private publishing; priority order §7 (CI blockers → narration → animation/visual → editing/QC/repair → research/script → long-form/Docuframe → packaging/sound/CI → acceptance/scorecard).
- **Current state:** PRs #552–#557 merged (main `28cab39`). PN-015 VERIFIED (run 51082196103 SUCCESS, 3 real repeats). AN-001 sandbox hardening merged via PR #554. CI-002 step 1 (per-language qualified routing, PR #557) merged and validate-green; post-merge main probe 51127306587 FAILED all-phrases — refined root cause is production chunking/decode context vs the qualified envelope (see CI-002 row). Step-2 fix in PR: Edge Indic script-run phrase splitting + Latin-span Qwen routing + bounded gate diagnostics. Unadjudicated same-class sites left untouched pending intent decision: `scripts/validate_chatterbox_audio.py`, `tools/live_narration_acceptance.py:108`.
- **In progress:** branch `arena/ac2f4408-ai-studio-automation` @ `e4e74d7` + CI-002 step-2 commits; PR + branch probes (hinglish default, hindi input) follow.
- **Last failing command:** `make_shorts.yml` run 51127306587 (main `28cab39`, default Hinglish) — phrase QA unresolved=[0,1,2,3,4,5]; artifact egress-blocked, annotation evidence only.
- **Next 3 actions:** (1) merge CI-002 step-2 PR on green CI + branch probes, then post-merge default-Hinglish `make_shorts` on main as live verification; (2) QC-001 multimodal audit (P9); (3) LF-001 kill/resume real test (P11).
- **Blockers needing owner:** YouTube OAuth/test-channel config (PB-001); Docuframe provisioning decision (DF-001); Manim/Blender install approval given 4 GB RAM (AN-001 real-render route).
