# Mission 04 — Visual Production, Motion Graphics and Cinematic Editing

Audit-first, same rules as Missions 01–03: nothing is claimed as executed unless a command ran
and its output was read; unit evidence never upgrades a claim to production-verified; gates are
not loosened to obtain green, and a tool that could not run must not return a passing report.

**Baseline:** `main` at `a5751b0` (Mission 03, PR #593, merged).
**Branch:** `arena/85f59532-ai-studio-automation`.

## Measured baseline, before any edit

| Subsystem | Where it lives | State found |
|---|---|---|
| Capability registry | `core/animation_registry.py` (293 lines) | **36 capabilities** already declared with renderer + entry point + honest status: **24 INTEGRATED, 7 PARTIAL, 5 BLOCKED**. Plus a declarative scene-spec validator with forbidden-key checks (no code execution from model-generated specs) and bounded resource limits (3840×2160, ≤60 fps, ≤300 s, ≤128 elements). |
| Visual director | `core/documentary_storyboard.py:infer_visual_type`, `core/animation_integration.py:select_animation_kind` | Exists in two places: 12 visual types (`archival, stock, ai_reconstruction, diagram, map, chart, timeline, document, person, location, interview, presenter`) with whole-word matching ("graph" must not match "photograph"), and 16 regex concepts mapped to named Manim/Blender scenes, refusing to fire on negated or ambiguous narration. |
| Manim | `src/code_video_manim.py`, `scripts/ci/renderer_smoke.py` | CI-proven: run **51633870260** (2026-12-24) SUCCESS installing `manim==0.19.0` and rendering a real scene. |
| Blender | `src/code_video_blender.py`, `src/production_v2/blender_orbit.py` (9 scene builders) | CI-proven: same run renders 8 frames through **CYCLES on CPU** with a keyframed rotation and re-encodes to MP4. |
| Remotion + GSAP | `motion_graphics/index.jsx` (278 lines), `package.json` pins `remotion@4.0.242`, **`gsap@3.12.5`** | CI-proven: `remotion-render-acceptance.yml` green on **5 consecutive runs** (latest 2026-12-25). Kinetic typography uses `useCurrentFrame` + `gsap.parseEase('power3.out')`. |
| Docuframe | `src/code_video_docuframe*.py`, `src/code_video_router.py` (backend manim/blender), 8 test files | Implemented and test-covered. |
| Cinematic camera | `core/cinematic_motion.py` | zoompan expressions, parallax, per-cut reframing; explicitly avoids whole-pixel zoom tremble. |
| Narration-triggered events | `src/narration_visual_events.py` | `declared_label_events` → `resolve_event_onsets` against word timestamps, bounded (8 events/scene, 600 words/scene). |
| **Black / frozen frames** | `core/quality.py:inspect_video` | **Already implemented** at programme level: `blackdetect=d=0.5:pix_th=0.05,freezedetect=n=-60dB:d=3`, plus perceptual-hash near-duplicate detection (the "repetitive visual patterns" guard) and frame-rate checks; >3% black refuses the render. |
| **Black source clips** | `core/source_sanitizer.py` | Strips black leaders, tails **and middle dead runs** from stock footage before they enter the timeline. |
| Asset provenance/licensing | `core/news_short_asset_provenance_qa.py`, `core/footage_sources.py`, `core/higgsfield_client.py`, `config/providers/approved_services.json` | Provenance QA asserts the scene's declared `visual_type` matches its rendered media; 73 licence/provenance/attribution references across the asset modules. |
| Checkpoints / resume | `core/jobs.py`, `core/db.py` | Stage checkpoint rows with resume and failure bookkeeping. |
| Audio side | Mission 03 | EQ, compression, 3× loudnorm from an immutable premaster, true-peak limiter, sidechain ducking, conditional de-essing. |

## Sandbox execution capability (all lines below are executed results)

| Tool | Result |
|---|---|
| ffmpeg | **v9.0.2 available** via `pip install imageio-ffmpeg` (PyPI wheel) |
| ffprobe | **available** via `npm i @ffprobe-installer/linux-x64` — the binary ships inside the npm tarball; `ffmpeg-static` does *not* work because its postinstall download is TLS-intercepted here |
| blackdetect / freezedetect / scdet / signalstats | present in this ffmpeg build (verified by `-filters`) |
| Manim | **not installable**: `pip install manim==0.19.0` fails because `pycairo==1.29.2` and `manimpango==0.7.1` publish **sdist only** and their meson build needs system cairo. The registry's blocker text said "manim + libcairo2/libpango not installed" — the executed cause is narrower and is now recorded. |
| Blender | **unavailable**: no blender.org in the egress allowlist → CI-only evidence |
| Remotion local render | **unavailable**: needs Chromium; `remotion browser ensure` downloads outside the allowlist → CI-only |
| cairosvg | **fails**: `cannot load library 'libcairo-2'` → confirms ANIM-22's blocker by execution |
| CPU / GPU | 2 CPUs, **no GPU, no `/dev/dri`, no `nvidia-smi`** |

So Mission 04's runtime evidence is necessarily **split**: FFmpeg/pixel/raster work is verifiable
here; Manim, Blender, Remotion and live providers are verified through dispatched CI, which this
repository already has wired (`renderer-provisioning.yml`).

## Findings that changed the work

1. **The only per-asset content check was far too loose to be a gate.**
   `core/animation_integration._motion_check` sampled 10 frames and required **four changed
   pixels out of 14,400 — 0.03% of the frame**. Measured directly: a solid-background slide with
   one 10×10 marker travelling across it was **ACCEPTED** by that check and is **REJECTED/REVIEWED**
   by the new gate. That is precisely the "static slides substituted for dynamic motion graphics"
   defect the mission forbids, and it was invisible because everything downstream trusts the pass.

2. **`scripts/ci/renderer_smoke.py` proved existence, not content.** Its whole verification was
   "file exists, non-zero, decodes". An empty Blender collection, an off-screen Manim scene, a
   Remotion composition stuck on frame zero and a still image encoded as video all satisfy it.

3. **No flash-frame detection existed anywhere.** A single-frame white spike — the classic
   corrupt-packet/cut artefact, and the one with a photosensitivity consequence — passed every
   check in the tree.

4. **Two of my own initial claims were wrong and are corrected here.** (a) I grepped for GSAP
   across `core src tools .github` and reported it absent; it is pinned in
   `motion_graphics/package.json@3.12.5` and drives the easing in the Remotion compositions — the
   grep simply did not include that directory. (b) I wrote that nothing looked for black or frozen
   frames; `core/quality.py` has done so at programme level for some time. Both claims were in
   draft prose before measurement finished.

## Shipped in this first increment

**`src/visual_content_qa.py`** — the asset-level rendered-content gate, filling gap 1–3.
It decodes a render **once** into 96×54 grayscale samples at 10 fps (≤900 frames) and measures:

| Signal | Rule |
|---|---|
| Black frames | frame mean ≤8 and peak ≤24 → ≥50% fails outright ("nothing was drawn"), >20% fails, any count warns |
| Flash frames | a sample ≥45 luma from **both** neighbours — an ordinary cut sits near one neighbour, so real edits are not flagged |
| Frozen spans | longest run of indistinguishable adjacent samples; >4 s fails a dynamic graphic |
| Motion | **two-signal**: accumulated changed-region fraction *and* first-to-last net change |
| Duration | actual vs expected with a documented tolerance, so a transition cannot silently eat timeline |
| Composition | width/height vs the requested aspect (`9:16`, `16:9`, `1.7778` all accepted) |
| Letterboxing | reported as `letterbox_suspected` with measurements — a dark band is not proof of an error, so it can never fail a render alone |

Missing FFmpeg **raises**; it does not return a passing report. `ffprobe` is optional — the module
falls back to parsing ffmpeg's own stream output, because pip-delivered builds ship ffmpeg alone and
a gate that dies on a missing optional binary gets switched off.

**Calibration, by measurement, not intuition.** My first motion metric used per-frame-pair change
area. Run against a faithful proxy of Manim `Create(Circle())`, it returned **FAIL — "render is
completely static"**, because a stroke being drawn moves only ~0.3% of pixels per sample. A quality
gate whose false positives are worse than the defects it catches is a gate that gets disabled, so the
metric became accumulated change (union of ever-moved pixels) *and* first-to-last net change. The
proxy is now a permanent test: `test_progressive_line_drawing_is_not_reported_as_a_still_image`.
The travelling-dot fixture remains **REVIEW** — it does move, so calling it static would be a lie,
and certifying it as a dynamic graphic would be worse.

**Wiring:** `_motion_check` now delegates to the shared gate (its raise-on-static contract and
message preserved, so the bounded re-render path in `render_animation` is unchanged);
`scripts/ci/renderer_smoke.py` runs the content gate on every Manim/Blender render and writes
`content_qa_*.json` into the artifact, while the cairo PNG asset is validated as a still — after a
single-frame PNG turned out to produce **zero** sampled frames through the `fps` filter, which would
have failed CI on its first run.

## Verification executed this turn

| Run | Result |
|---|---|
| `tests/test_visual_content_qa.py` | **21 passed** — every case encodes a real clip with ffmpeg: black render, pure still, 2-frame flash, 6 s frozen span, 16:9-in-9:16, duration drift, letterbox bars, PNG asset |
| Adversarial comparison vs the old check | old **ACCEPTED** near-static slide; new gate rejects; genuine motion passes both |
| Animation + registry + manim/blender + quality + sanitizer + production-speech | **85 passed, 18 skipped** (skips are the absent local engines) |
| Visual/cinematic/remotion/docuframe/footage/render subset | **616 passed, 2 failed** — both environmental (`streamlit` dashboard dep, absent by design in `requirements-ci.txt`); the one real regression my change caused (`AnimationChecks::test_motion_and_bounded_rerender`, pinned to the old sampler's fixed 10-frame count) was fixed by asserting the behaviour the test exists to protect |

## The CI calibration loop (this is the part worth reading)

Three runs of `Renderer provisioning` on this branch, each one informative:

| Run | Outcome | What it taught |
|---|---|---|
| `52112138391` | **FAILED** in "Render and validate real assets", exit 1, *no readable cause* | My own import bug: the workflow runs `python scripts/ci/renderer_smoke.py` **by path**, so `sys.path[0]` is `scripts/ci`, not the repo root, and `from src.visual_content_qa import ...` raised before any renderer ran. Reproduced locally. This is the second mission in a row where a CI failure was undiagnosable from its exit code because logs and artifacts sit on blob storage — so the script now installs an excepthook that emits a `::error` annotation. |
| `52112519770` | **FAILED**, annotation: `Smoke: rendered-content QA failed: render is static: only 0.87% of the frame ever changed (needs 1.5%)` | The annotation worked, and it caught **a false positive in my own gate**. A real Manim `Create(Circle())` at `-ql` genuinely moves under 1.5% of an 854×480 frame; at 96×54 sampling a thin stroke is invisible to a per-step counter (my local reproduction measured *zero* qualifying steps). |
| `52112976372` | **SUCCESS** — Manim, Blender (CYCLES/CPU) and cairosvg renders all cleared the pixel gate | Real execution evidence for three engines under the new content standard, in one run. |

The response to run 2 was the discipline being tested. I did **not** lower
`min_changed_region_fraction` until the Manim render passed — relaxing a standard until observed
output clears it is how a gate becomes decoration. Instead the *claim* was wrong: `FAIL` is now
reserved for a render where nothing moved at all (both accumulated-region and first-to-last-net
change at the sampling floor). Quiet-but-real motion falls through to the marginal-motion **REVIEW**
alongside the solid slide carrying a small travelling marker — neither gets a clean PASS, neither
gets falsely rejected. The CI case is pinned as
`test_ci_measured_small_progressive_stroke_is_not_called_a_still`.

`verify()` now also emits a `::notice` line per render with `region/net/frozen/flashes/black/size`,
so a green run still leaves readable numbers behind. Run **`52113336234`** (SUCCESS) returned:

| render | verdict | changed region | net change | frozen | flashes | black | size |
|---|---|---|---|---|---|---|---|
| `blender.mp4` (CYCLES/CPU, keyframed cube) | **PASS** | **0.1798** | 0.1559 | 0.10 s | 0 | 0 | 320×180 |
| `Smoke` (Manim `Create(Circle())`, `-ql`) | **REVIEW** | 0.0087 | 0.0087 | 0.90 s | 0 | 1 | 854×480 |
| `cairo.png` (svg raster asset) | **REVIEW** | 0.0000 | 0.0000 | 0.00 s | 0 | 0 | 64×64 |

That is the gate doing the job a decodability check cannot: an 18%-of-frame 3D animation is
certified, a quiet 0.87% vector draw is flagged for inspection rather than either rejected or
blessed, and a legitimately static raster asset is not failed for lacking a timeline. The Manim row
also quantifies remaining work item 2 — the CI fixture is a one-second small circle, which is thin
evidence of the engine's capability even though it is now *honestly* thin evidence.

## Still open in Mission 04

1. **Registry statuses are unmeasured for the INTEGRATED majority.** 24 capabilities are
   "wired and callable", not "rendered and inspected". The new gate makes them measurable; each
   upgrade still needs a render.
2. **Blender and Remotion evidence is 2026-12-24/25 dated** and predates this gate; needs a fresh
   `renderer-provisioning` run carrying `content_qa_*.json`.
3. **GPU/resource detection exists for the voice path only** (`core/voice.py`, `core/presenter.py`);
   no video-render path detects GPU or Intel iGPU limits.
4. **Flash/black/frozen coverage is asset-level now, but not yet enforced inside the three
   pipelines' per-scene render loops** (they run at package level).
5. **Aspect-specific composition** is measured but not *authored* — nothing yet repositions
   elements per aspect ratio; it only rejects a wrong-ratio render.
6. Kinetic typography breadth: one Remotion composition with GSAP easings, not a template library.
