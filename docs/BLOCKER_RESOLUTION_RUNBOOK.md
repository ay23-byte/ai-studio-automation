# Production Blocker Resolution Runbook (§14 & §22)

Companion to `python run.py doctor` (`core/health.py`) and `docs/engineering_ledger.{json,md}`.
Every item below is **genuinely blocked** by external runtimes, owner credentials,
or missing supplied media — never marked `VERIFIED` until real execution succeeds.

---

## 1. Optional Animation & Render Engines (`AN-001`, `DF-001`)

| Blocker | `run.py doctor` Class | Min Host Sizing | Exact Unblock Procedure | Verification Command |
|---|---|---|---|---|
| **Docuframe (`DF-001`)** | `dependency_defect` | 4+ CPUs, 16 GB RAM, 30 GB disk | Install the pinned upstream `docuframe` CLI from your approved source/license into PATH (do not mix unpinned releases). Note: `src/code_video_docuframe.py` already enforces bounded timeouts and requires post-narration `docuframe check`. | `docuframe doctor && python run.py doctor` |
| **Manim (`ANIM-19`)** | `dependency_defect` | 4+ CPUs, 8–16 GB RAM | Ubuntu/Debian: `sudo apt-get install -y ffmpeg libcairo2-dev libpango1.0-dev pkg-config fonts-dejavu-core fonts-noto-core && python -m pip install manim==0.19.0` (matches `.github/workflows/validate.yml`). | `python -m pytest tests/test_v2_real_animation.py -q` (with opt-in env) |
| **Blender (`ANIM-23/25/26/33`)** | `infrastructure_limitation` | 4+ CPUs, 16 GB RAM (GPU optional) | Ubuntu/Debian: `sudo apt-get install -y blender` (or pinned tarball from `blender.org` matching CI runner). Ensure `blender --version` runs headless cleanly. | `blender --background --version && python run.py doctor` |
| **Remotion + Chromium (`ANIM-03/06/17/27`)** | `dependency_defect` | 4+ CPUs, 8 GB RAM | Node 22 is required. Run `cd motion_graphics && npm ci` and ensure Chromium deps are installed (`npx remotion browser ensure`). | `python -m pytest tests/test_remotion_render_acceptance.py -q` |
| **`cairosvg` / `libcairo2` (`ANIM-22`)** | `dependency_defect` | Any | Ubuntu/Debian: `sudo apt-get install -y libcairo2 libraqm0`. Also enables complex Devanagari text shaping on Pillow thumbnails/slates. | `python -c "import cairosvg; print('OK')"` |

*Note on zero-cost hardware encoding:* On local Intel Iris Xe Linux/Windows machines, follow `docs/LOCAL_INTEL_GPU_SETUP.md` (`VIDEO_ENCODER=auto` or `h264_qsv`). CI continues defaulting safely to `libx264`.

---

## 2. Reference Benchmark Videos (§3)

- **Blocker class:** Missing supplied input files.
- **Missing files:** *Japan: The Miracle of Rebirth* (~1080p60) and *China: The Rise of a Giant* (~1080p60).
- **Procedure:** Place accessible local MP4 copies outside Git (e.g. `/data/references/`), then run FFprobe pacing/resolution/LUFS analysis and visual frame sampling before updating `docs/REFERENCE_QUALITY_BENCHMARK.md`. Never fabricate comparative metrics without inspecting the actual files.

---

## 3. Authorized Private YouTube Publishing (`PB-001`)

- **Blocker class:** `missing_owner_authorization`.
- **Policy:** `production_privacy_status: "private"` is strictly enforced; do NOT set `ALLOW_PUBLIC_PUBLISH=true` without explicit owner approval.
- **Procedure:**
  1. Generate OAuth credentials for an **authorized test channel** using `python get_refresh_tokens.py`.
  2. Configure repository/environment secrets: `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`, and lock `YT_CHANNEL_ID` (or `YT_CHANNEL_HANDLE`).
  3. Confirm `[OK] YouTube credentials`, `[OK] YouTube channel lock`, and `[OK] upload privacy` via `python run.py doctor`.
  4. Run a private-only upload test and verify the receipt JSON + duplicate-upload guard.

---

## 4. Full 15-Case Production Acceptance Matrix & Certification (`AC-001`, `AC-002`)

- **Blocker class:** `external_provider_limitation` (requires live LLM/TTS/media provider API keys and full CI runner compute for 5/15/30-minute documentaries).
- **Procedure:**
  1. Execute all 15 canonical cases on an unchanged qualified `main` commit (General Shorts EN 30s / HI 60s / Hinglish 90s; Daily News EN 30s / HI 60s / Hinglish 90s; Documentary EN/HI/Hinglish × 5m/15m/30m).
  2. Demonstrate 3 consecutive qualified passes per pipeline on that unchanged commit.
  3. Aggregate actual build folders honestly:
     ```bash
     python scripts/acceptance_matrix_report.py \
       --builds-root /path/to/acceptance_builds \
       --output-dir build/acceptance_matrix
     ```
  4. Confirm `overall_ready: true` (requires `15/15 CERTIFIED`, score ≥ 95.0 on every case, all 4 mandatory gates `PASS`, and `3/3` consecutive passes per pipeline).
  5. Record exact commit SHAs, workflow run URLs, and artifact digests in `docs/engineering_ledger.{json,md}` before updating any requirement status to `VERIFIED`.
