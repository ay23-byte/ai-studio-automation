# Installation

Local installation of the studio: pipelines, dashboard and the offline test suite.
Hosted deployment is a separate, optional topic and is **not** covered here.

## Requirements

- Python **3.11** (what CI and the workflows use).
- `git`.
- FFmpeg and FFprobe. Rendering, probing, quality checks and most end-to-end tests
  need both. The pinned CI pair is FFmpeg 7.0.2 plus the `@ffprobe-installer`
  binary; any recent build with libx264, libass and `xfade` works for local use.
- No paid account is required. The project runs under a zero-paid policy by default
  (`FREE_ONLY_MODE`); paid providers stay disabled unless you explicitly enable them,
  which this document does not do.

## 1. Clone and create a virtual environment

```bash
git clone https://github.com/ay23-byte/ai-studio-automation.git
cd ai-studio-automation
python3.11 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
```

## 2. Install dependencies

| Goal | Command |
|---|---|
| Automation only (pipelines, no dashboard/Chatterbox) | `pip install -r requirements-ci.txt` |
| Automation plus tests | `pip install -r requirements-ci.txt -r requirements-dev.txt` |
| Full local install (adds Streamlit and Chatterbox) | `pip install -r requirements.txt` |
| Optional local API | `pip install -r requirements-api.txt` |

Chatterbox pulls several GB of PyTorch and is optional; CI never installs it. If you do
not install it, the documentary narrator must be one of the supported engines
(`edge`, `nvidia_magpie`, `chatterbox`) and a documentary build refuses a robotic
narrator by default.

## 3. Install FFmpeg/FFprobe the same way CI does

```bash
python -m pip install --only-binary=:all: --require-hashes -r scripts/ci/media-tools/requirements.txt
ln -sf "$(python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')" /usr/local/bin/ffmpeg

npm ci --prefix scripts/ci/media-tools --ignore-scripts --no-audit --no-fund
ln -sf "$PWD/scripts/ci/media-tools/node_modules/@ffprobe-installer/linux-x64/ffprobe" /usr/local/bin/ffprobe
```

`scripts/ci/install_media_tools.sh` does this inside GitHub Actions and requires
`RUNNER_TEMP` and `GITHUB_PATH`. On a normal machine, use the commands above or your
distribution's FFmpeg package. Verify:

```bash
ffmpeg -version | head -1
ffprobe -version | head -1
```

## 4. Configure (minimum)

Copy `.env.example` if present, or create `.env` for local runs. Never commit it. The
dashboard loads `.env` automatically; CLI runs inherit your shell environment. See
[CONFIGURATION.md](CONFIGURATION.md) for the full reference. With no configuration at
all the studio still runs the free/offline paths (Edge TTS, local graphic cards,
Pexels/NASA-style free sources that need no key).

## 5. Verify the installation

```bash
python -m compileall -q core scripts tests run.py dashboard.py
python -m pytest tests -q
```

The suite skips real-media tests when FFmpeg/FFprobe are absent; a green run without
them still proves the code paths but not rendering. To run the real offline renders:

```bash
python -m pytest tests/test_e2e_shorts_render.py tests/test_review_release_e2e.py -q
```

## 6. Run things

```bash
# Full test suite, unittest style (what one CI job runs)
python -m unittest discover -s tests

# Dashboard (local only — it has no authentication; never expose it publicly)
streamlit run dashboard.py

# A Short from a reviewed script using free providers (Edge TTS needs network), no upload
python scripts/render_standard_short_review.py --script path/to/script.json --language english

# Package a finished build for human review (writes shared_review_package/)
python scripts/package_standard_short_review.py --build-dir build/job_7 --video output/shorts_7.mp4

# Back up and drill the local workspace
python scripts/studio_backup.py create  backups/workspace.zip
python scripts/restore_drill.py --archive backups/workspace.zip --destination /tmp/drill
```

## 7. Where files go

| Path | Contents | Tracked in Git? |
|---|---|---|
| `output/` | Rendered MP4s, logs, sidecars | No |
| `build/job_<id>/` | Per-build stages, evidence, packages | No |
| `state/` | Duplicate ledger, seen caches | Restored from the `automation-state` branch in CI; not committed to `main` |
| `db/studio.sqlite` | Local job/project database | **No.** It must stay untracked; CI asserts `git ls-files -- db/studio.sqlite` is empty. Never commit a live database. |

## Common problems

- **`ffprobe` not found:** install it and confirm `ffprobe -version` works in the same
  shell that runs the tests.
- **Tests write outside a sandbox:** `AI_STUDIO_DB_PATH`, `AI_STUDIO_BUILD_DIR`,
  `AI_STUDIO_OUTPUT_DIR` and `AI_STUDIO_STATE_DIR` redirect state; tests already point
  them at a temporary directory.
- **Pip tries to build PyTorch:** you asked for `requirements.txt`; use
  `requirements-ci.txt` unless you want Chatterbox.
- **A documentary refuses to start:** read the error. It commonly means a robotic or
  unrecognised narrator, an incomplete narration report, unsupported claims/numbers, or
  missing source evidence — not an installation fault.
