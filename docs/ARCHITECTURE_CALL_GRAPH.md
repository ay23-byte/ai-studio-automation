# Production Architecture, Dependency & Call Graph

**Date:** 2026-12-24  
**Branch:** `arena/6e6115bb-ai-studio-automation` (base `ad7a8de`, Merge PR #562)  
**Method:** Generated from live AST import inspection of the actual repository entry points and core modules (no invented edges).

---

## 1. Entry Points & Three Production Pipelines

| Pipeline | Entry Point(s) | Core Orchestrator | Editor / Renderer | Packaging & QA |
|---|---|---|---|---|
| **General Shorts (9:16)** | `run.py cmd_shorts`, `run_daily.py` (`make_shorts.yml`) | `core/pipeline.py:build_shorts` | `core/editor_shorts.py` (`_enc()` -> `VIDEO_ENCODER`, default `libx264`), `core/graphic_scenes.py` (`vertical=True`), `core/map_scene.py` | `core/production_package.py:write_package` → `production_scorecard.{json,md}` + `reproducibility_manifest.json` |
| **Daily News Shorts (9:16)** | `run_daily.py` (`daily-news-auto-short.yml`), `core/news_auto.py`, `core/news_short_production.py` | `core/pipeline.py:build_shorts` *(and standalone `core/news_short_production.py`)* | `core/editor_shorts.py` / `core/news_short_production.py` | `core/news_source_verification.py`, `core/news_editorial.py`, `core/news_semantic_qa.py`, `core/asset_licensing.py` |
| **Long-Form Documentary (16:9, 5–30 min)** | `run.py cmd_long`, `run.py cmd_both`, `run_daily.py` (`make_longform.yml`) | `core/pipeline.py:build_longform` | `core/editor_longform.py` (`_enc()`, SHA-256 `_cached_seg`), `core/graphic_scenes.py`, `core/map_scene.py`, `core/parallax.py` | `core/production_package.py:write_package`, `core/research_verification.py`, `core/documentary_research_engine.py`, `core/asset_licensing.py` |
| **Unified Studio / Code-Video Router (opt-in)** | `src/studio_controller.py` (`unified-studio.yml`) | `src/production_v2/pipeline.py` (31 modules) | `src/code_video_router.py` → Remotion / Manim / Blender / SVG | `src/studio_quality.py`, `src/code_video_isolation.py` |

---

## 2. Shared Core Dependency Graph (AST-Verified)

```text
run.py (531L)
  ├─► core.pipeline (2833L)
  │     ├─► core.visual_style_bible (608L)   [BOTH build_longform AND build_shorts]
  │     ├─► core.graphic_scenes (1011L)      [charts, timeline, kpi, comparison, lower_third, evidence, chapter_title]
  │     │     ├─► core.visual_style_bible
  │     │     ├─► core.map_scene (460L)      [Natural Earth coastlines, routes, pulses, graticule]
  │     │     ├─► core.ffmpeg_utils (359L)   [FFMPEG_BINARY, safe filter_path, opt-in h264_qsv/vaapi]
  │     │     └─► core.fonts
  │     ├─► core.editor_shorts (198L)        [_enc(), parallax, cinematic_motion, source_sanitizer, sound_effects]
  │     ├─► core.editor_longform (414L)      [_enc(), SHA-256 _cached_seg, visual_consistency, documentary_audio_engine]
  │     ├─► core.animation_integration       [routes explicit concept scenes to Manim/Blender when installed]
  │     ├─► core.production_speech / core.voice
  │     ├─► core.documentary_research_engine (580L)
  │     ├─► core.research_verification (515L) [credibility tiers, dedup, contradictions, freshness]
  │     ├─► core.asset_licensing              [dynamic font_licence metadata]
  │     ├─► core.quality / core.audio_quality / core.visual_integrity
  │     └─► core.production_package (900L)
  │           ├─► core.production_scorecard (357L) [100-pt rubric, unmeasured=0, 4 mandatory gates]
  │           └─► reproducibility_manifest.json    [secret-free SHA-256 digests]
  ├─► core.recovery (284L)                   [bounded resume, error classification, upload-evidence guard]
  ├─► core.publish / core.release_gate       [private-by-default YouTube upload policy]
  └─► core.script_engine / core.content_lab

run_daily.py (226L)
  └─► core.pipeline (build_shorts / build_longform), core.recovery, core.publish, core.release_gate

core.news_short_production (464L) [dedicated Daily News builder]
  └─► core.asset_licensing, core.audio_production, core.audio_quality, core.ffmpeg_utils (video_encoder_args),
      core.news_short_evidence, core.production_package (write_package_scorecard), core.review_contract,
      core.source_sanitizer, core.visual_integrity, core.visual_style_bible, core.voice
      [NOTE: intentionally preserves approved-media-only contract — does not replace footage/stills with graphic cards]

src.code_video_router (90L)
  └─► core.code_video_v3, src.code_video_blender, src.code_video_isolation,
      src.code_video_manim, src.code_video_remotion (optional style_bible -> motion_graphics/index.jsx),
      src.code_video_svg_render
```

---

## 3. Disconnected, Duplicated, Partial & Blocked Inventory

| Component | Classification | Exact Finding |
|---|---|---|
| `core/news_short_production.py` vs `core/pipeline.py:build_shorts` | **Aligned on style bible, scorecard & encoder** | Both now persist `visual_style_bible.json`, emit honest `production_scorecard.{json,md}`, and honor `VIDEO_ENCODER`. `core/news_short_production.py` intentionally preserves its approved-media-only rule (never swaps news footage/stills for generic cards). |
| `src/production_v2/` (31 modules) | **Parallel architecture (opt-in)** | Invoked via `src/studio_controller.py` / `unified-studio.yml` alongside the primary `core/pipeline.py` engine. |
| `core/code_video_v3.py`, `src/code_video_svg.py`, `motion_graphics/index.jsx` | **Parallel render specs** | Share conceptual kinds (`bars`/`line`/`chart`/`timeline`/`diagram`) with different schema subsets; `core/code_video_v3.py` & `src/code_video_svg.py` do not yet carry `donut`/`kpi`/`comparison`/`area`. |
| `src/code_video_manim.py` / `src/code_video_blender.py` | **Blocked (infra) + narrow scope** | Binaries not installed in this cloud sandbox; current scenes cover sine/cosine/quadratic (Manim) and conceptual orbit (Blender). |
| `DF-001` Docuframe | **Blocked (dependency)** | Not installed; requires pinned package provisioning and license check. |
| `cairosvg` / `libcairo2` | **Blocked (sandbox lib)** | Python package fails import (`no library called "cairo-2"`). |
| `PB-001` YouTube OAuth publishing | **Blocked (owner auth)** | OAuth test-channel credentials not configured locally; `production_privacy_status: "private"` preserved by manifest invariants. |
| Reference videos (*Japan*, *China*) | **Blocked (missing files)** | Not present in workspace/sandbox; no fabricated frame analysis claimed (`docs/REFERENCE_QUALITY_BENCHMARK.md`). |
| `CI-002` phrase-QA / Doc `#271`–`#273` | **Partial (external CI)** | Open PR `#563` targets `मैगनेट`/`17,000` (left untouched on this branch); Doc `#271`–`#273` thin-dossier/Hinglish/rate-limit runs require live CI verification. |

---

## 4. Non-Negotiable Safeguards Confirmed in Graph
- **No arbitrary code execution:** `src/code_video_isolation.py` + `src/code_video_router.py` validate numeric scene specs only (POSIX rlimits, env allowlist, timeout group-kill).
- **Private publishing default:** Verified across `docs/audit/protected-workflow-manifest.json` (`49` workflows, `52` immutable files, `239` monitored files).
- **Honest unmeasured scoring:** `core/production_scorecard.py` assigns `0` (`None`) to unmeasured dimensions and requires 4 independent mandatory gates.
