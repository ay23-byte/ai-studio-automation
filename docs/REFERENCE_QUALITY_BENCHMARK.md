# Reference-Quality Benchmark Report

**Date:** 2026-12-24  
**Branch:** `arena/6e6115bb-ai-studio-automation` (base `ad7a8de`, Merge PR #562)  
**Scorecard module:** `core/production_scorecard.py` (target ≥ 95.0/100; unmeasured categories score `0`)

---

## 1. Reference Video Availability Statement (Honest Limitation)

The mission references two target documentary benchmarks:
1. *Japan: The Miracle of Rebirth* (~1920×1080, 60 FPS target)
2. *China: The Rise of a Giant* (~1920×1080, 60 FPS target)

**Neither reference video file is present in the workspace, repository, or sandbox environment.** No external streaming download URLs were supplied, and sandbox egress is restricted to GitHub, npm, and PyPI hosts.

**Strict honesty rule:** Zero frame, pacing, cut-rate, audio LUFS, or visual-composition claims are fabricated about those two videos. To execute a true frame-by-frame comparative benchmark against those exact references, upload them (or grant read access to locally stored MP4s) and run the studio inspection + scorecard pipeline against them.

---

## 2. What Was Actually Implemented, Rendered, and Inspected

Instead of guessing or writing a plan-only memo, the visual/editorial production stack was upgraded inside the existing repository architecture and exercised via **four real H.264 MP4 renders** using FFmpeg (`imageio-ffmpeg` bundled `ffmpeg-linux-x86_64-v9.0.2`), synthesized original music beds (`core/audio_production.py:create_original_music_bed`), and synthesized sound effects (`core/sound_effects.py`):

| Demo Render | Resolution & Aspect | Theme (`core/visual_style_bible.py`) | Duration | Size | FFmpeg Decode | `blackdetect` | Audio (`volumedetect`) |
|---|---|---|---|---|---|---|---|
| `/tmp/studio_demos_v2/demo1_historical_paper_1080p.mp4` | 1920×1080 (16:9) | `vintage_archival_paper` | 15.50s | 2,733 KB | `rc=0`, 0 errors | 0 black events | mean `-25.5 dB`, peak `-1.4 dB` (music+SFX underscore only; no narration track) |
| `/tmp/studio_demos_v2/demo2_economic_dark_1080p.mp4` | 1920×1080 (16:9) | `dark_cinematic_editorial` | 19.00s | 2,599 KB | `rc=0`, 0 errors | 0 black events | mean `-26.2 dB`, peak `-1.4 dB` (music+SFX underscore only; no narration track) |
| `/tmp/studio_demos_v2/demo3_daily_news_9x16.mp4` | 1080×1920 (9:16) | `editorial_newsroom` | 9.47s | 686 KB | `rc=0`, 0 errors | 0 black events | mean `-23.4 dB`, peak `-1.4 dB` (music+SFX underscore only; no narration track) |
| `/tmp/studio_demos_v2/demo4_science_wave_1080p.mp4` | 1920×1080 (16:9) | `science_blueprint` | 8.00s | 2,522 KB | `rc=0`, 0 errors | 0 black events | mean `-22.7 dB`, peak `-1.4 dB` (music+SFX underscore only; no narration track) |
| `/tmp/studio_demos_v2/demo5_geo_map_1080p.mp4` | 1920×1080 (16:9) | `dark_cinematic_editorial` | 6.00s | 1,551 KB | `rc=0`, 0 errors | 0 black events | SFX cues only (no narration track); Mumbai → Singapore → Tokyo curved route animation |

*(Generated binary MP4/PNG demo files live in `/tmp/studio_demos_v2/` outside Git so large media artifacts are not committed to the repository. Demo 4 is a deterministic numpy/Pillow wave-superposition simulation; Manim & Blender remain optional/blocked on installation.)*

### Capabilities Upgraded in This Branch
- **`core/visual_style_bible.py`**: 6 deterministic project-wide themes (`dark_cinematic_editorial`, `vintage_archival_paper`, `science_blueprint`, `economic_ledger`, `editorial_newsroom`, `space_cosmos`), easing functions (`ease_out_cubic`, `ease_out_quint`, `ease_in_out_cubic`, `ease_out_expo`, `ease_out_back`), Devanagari-safe serif/sans/mono font loaders, cached texture/vignette background generator, and topic-to-style resolver.
- **`core/pipeline.py` (all 3 pipelines)**: Both `build_longform` AND `build_shorts` (shared by General Shorts and Daily News Shorts) resolve and persist ONE project-wide `visual_style_bible.json` and pass `style=style_bible` to `render_graphic_scene` (with `vertical=True` in Shorts), `render_chapter_title` (with `period=`), and `render_context_graphic`.
- **`core/graphic_scenes.py`**: Unified 16:9 & 9:16 renderer consuming `visual_style_bible` with animated `bar`, `line`, `area`, `donut`, `comparison`, `kpi`, `lower_third`, `timeline`, `evidence`, `chapter_title`, and `context_graphic` forms, clean rounded tick bounds (`_nice_upper` including `1.25`/`1.5` multipliers), true RGBA-composited translucent watermarks/washes, proportional comparison bars, snap-to-exact terminal counter values, and `.source.json` provenance sidecars.
- **`core/map_scene.py`**: Natural Earth coastline renderer (no political borders) with dynamic style palettes, curved great-circle-style routes, concentric pulse rings, latitude/longitude graticule labels, compass rose, and era badge.
- **`core/production_package.py`**: Added secret-free `build_reproducibility_manifest` / `write_reproducibility_manifest` (automatically emitted by `write_package` as `reproducibility_manifest.json` with SHA-256 digests of `script.json`, `visual_style_bible.json`, `asset_manifest.json`, `licenses.csv`, `production_package.json`, `production_scorecard.json`, `research_verification.json`, `narration_qa.json`, git HEAD, Python/platform versions).
- **`src/code_video_remotion.py` & `motion_graphics/index.jsx`**: Optional `style_bible` prop pass-through (omitted when `None` for backwards compatibility) plus optional `styleBible` theme tokens and animated SVG `line`/`chart` clipPath + area gradient in `StudioMotion`.
- **`core/asset_licensing.py`**: Replaced hardcoded `"DejaVu font licence recorded"` with dynamic `metadata.get("font_licence")`.
- **`core/production_scorecard.py`**: 100-point honesty-first rubric (`TARGET_SCORE = 95.0`) where unmeasured dimensions receive `0` points (`score: null`), plus 4 independent mandatory release gates and deterministic JSON/Markdown writers.
- **`tests/test_longform_segment_resume.py`**: Real non-mocked FFmpeg integration proof that `core/editor_longform._cached_seg(..., reuse=True)` skips re-encoding valid SHA-256-verified segments, repairs ONLY a corrupted/truncated segment on resume, and invalidates cleanly on duration change.

---

## 3. Defects Caught by Real Pixel Inspection & Fixed

Inspecting all 12 extracted PNG keyframes visually revealed **real rendering defects** that unit tests alone did not catch. Each was repaired at its root cause and re-inspected pixel-by-pixel:

1. **Black ocean on maps (`core/map_scene.py`)**: `image.paste(overlay, (0, 0), mask)` replaced ocean pixels with transparent `(0,0,0)` from the overlay. **Fixed** by multiplying overlay alpha with the panel clip mask via `ImageChops.multiply` and compositing with `Image.alpha_composite`.
2. **Diagonal coastline chord across northern India (`core/map_scene.py`)**: Per-vertex bounding filtering dropped Eurasian vertices north of `lat1 + 20`, causing polygons to close straight across the subcontinent. **Fixed** by culling polygons solely by full bounding box and keeping all vertices of kept polygons so coastlines stay exact.
3. **Header collision on `d1_map.png` (`core/map_scene.py`)**: Long title collided with `"Historical Era"` badge. **Fixed** by reserving badge width and auto-fitting title font size inside remaining horizontal space.
4. **Opaque watermarks (`core/graphic_scenes.py`)**: Chapter numerals (`01`, `02`) and timeline era badge rendered solid opaque red instead of translucent editorial watermarks. **Fixed** with RGBA overlay compositing helpers (`_alpha_text`, `_alpha_rect`).
5. **Timeline title/badge overlap (`core/graphic_scenes.py`)**: `"Key Stages of Overland Exchange"` collided with `"Stage 4"`. **Fixed** by right-aligning and scaling the badge cleanly clear of the headline row.
6. **Area chart y-axis ticks & headroom (`core/graphic_scenes.py`)**: Raw unrounded ticks (`111.24`, `222.48`, `333.72`, `444.96`) and tight `"100"` placement near the y-axis. **Fixed** with `_nice_upper` (clean `0, 125, 250, 375, 500` ticks for max `412`) and left-margin clearance for index-0 point labels.
7. **KPI underline spacing & card balance (`core/graphic_scenes.py`)**: `"4.12x"` hugged the gold divider rule; vertical 9:16 comparison cards had excess blank space; eased readouts stopped slightly short of targets (`239.48` vs `240`). **Fixed** with balanced vertical lockup padding, proportional numeric bars in comparison cards, and terminal snap at `eased > 0.97`.
8. **Map period-badge mid-word truncation (`core/map_scene.py`)**: `"Geographic Route Animation Demo"` sliced to `"Geographic Route Anima"` due to a hardcoded `[:22]` cap. **Fixed** by dynamically auto-fitting the badge font size within `36%`/`42%` of content width, falling back to word-boundary ellipsis only if still wider, and re-inspecting `d5_map_keyframe_v2.png`. Also routed `map_scene.py`'s FFmpeg encode through `video_encoder_args(...)`.

*Clarification on `"ENGINEERING PHYSICS"` footer in `v2_d1_chapter.png`:* Verified NOT hardcoded in `core/graphic_scenes.py` — it comes from `core/config.py:52` (`CHANNEL_NAME`), the legitimate brand identity of this repository.

---

## 4. Production Scorecard Status (Honest — Unmeasured = 0)

Per the mission's honesty rules, **production scorecards cannot claim ≥ 95/100 from synthetic/demo renders alone**.

| Dimension | Status in Sandbox | Reason / Missing Evidence |
|---|---|---|
| Visual craft, typography, maps, data graphics, physics wave demo | **Demonstrated locally (5 synthetic demos)** | 5 real H.264 MP4 renders in `/tmp/studio_demos_v2/` (historical paper, dark economic, 9:16 news, science wave physics, geographical map corridor), 0 decode errors, 0 black frames, keyframes inspected pixel-by-pixel. Live B-roll/narration scenes not yet run here. |
| Reference video frame/motion parity (60 FPS target) | **UNMEASURED (0)** | Reference videos absent; current sandbox demos rendered at editorial 30 FPS / local CPU. |
| Multilingual live narration (EN/HI/Hinglish) | **CI-verified historically (PN-015/PN-016); PR #563 merged, PR #564 open** | PR #563 merged (`2026-12-24T05:35:48Z`); PR #565 passed 12/12 CI checks (`production-speech` en/hi/hinglish green) and merged (`094979ce`). PR #564 (D28 Hindi retry prompt) remains open. |
| Remotion / Manim / Blender / Docuframe real renders | **BLOCKED (0)** | `libcairo.so.2`, Manim, Blender, and Docuframe are not installed in this 2-CPU / 4 GB sandbox. |
| Daily Shorts / News / Long-form 15-case matrix + 3× consecutive runs | **UNMEASURED (0)** | Requires live CI/cloud LLM + media provider keys and unchanged-commit acceptance runs. |
| YouTube private publishing receipt + idempotency | **BLOCKED (0)** | YouTube OAuth test channel not configured locally. |

---

## 5. Required Actions to Reach ≥ 95/100 Verified Production Quality

1. **Supply reference videos** (or local paths/hashes) for *Japan: The Miracle of Rebirth* and *China: The Rise of a Giant* to perform real side-by-side pacing, typography, color, motion, and audio-mix measurements.
2. **Review/merge PR #564** (D28 Hindi-specific Devanagari corrective prompt) and draft **PR #566** (daily production duplicate/no-video outcomes); run live API-key CI acceptance runs on an unchanged commit (PR #563 is already merged, and PR #565 passed 12/12 checks and merged at `094979ce`).
3. **Provision optional heavy renderers** (`libcairo2`, Manim, Blender, pinned Docuframe) only on a runner sized above 4 GB RAM, or keep verified Python/Pillow + Remotion + FFmpeg path as the primary deterministic renderer.
4. **Configure authorized YouTube OAuth test credentials** (strictly keeping `production_privacy_status: "private"` and no public publish without explicit authorization).
5. **Re-run the 15-case acceptance matrix** (3 pipelines × en/hi/hinglish × target durations) and populate `core/production_scorecard.py` strictly from measured artifacts.
