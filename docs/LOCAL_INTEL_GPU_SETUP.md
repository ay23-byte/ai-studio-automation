# Local Intel Iris Xe GPU Setup

This repository supports **opt-in Intel Iris Xe hardware acceleration** when running locally on your own Windows or Linux machine (or via a self-hosted GitHub Actions runner).

> **Note:** Cloud sandboxes and standard GitHub-hosted `ubuntu-latest` runners do not expose a local Intel GPU (`/dev/dri` is absent), so CI defaults deterministically to CPU `libx264`. Setting `VIDEO_ENCODER` changes behavior only on hosts that pass a real 1-frame hardware encode probe; otherwise it safely falls back to `libx264`.

---

## 1. Hardware-Accelerated FFmpeg Encoding (`core/ffmpeg_utils.py`)

Both `core/editor_shorts.py` and `core/editor_longform.py` honor `VIDEO_ENCODER`:

| Value | Behavior |
|---|---|
| `libx264` *(default)* | Deterministic CPU H.264 encoding (used in CI). |
| `h264_qsv` | Intel QuickSync Video (Windows & Linux Iris Xe). Runs a 1-frame probe first; falls back to `libx264` if unavailable. |
| `auto` | Probes `h264_qsv` first, then falls back cleanly to `libx264`. |
| `h264_vaapi` | Linux VAAPI probe via `VAAPI_DEVICE` (default `/dev/dri/renderD128`). Generic `yuv420p` filter graphs fall back safely to `libx264` because VAAPI requires explicit `-vaapi_device` + `format=nv12,hwupload`. |

### Windows (PowerShell)
1. Install an FFmpeg build with QuickSync (`h264_qsv`), e.g. `winget install Gyan.FFmpeg`.
2. Ensure the latest **Intel Arc & Iris Xe Graphics** driver is installed.
3. Verify QuickSync works:
   ```powershell
   ffmpeg -hide_banner -f lavfi -i color=c=black:s=128x128:r=30:d=0.1 -frames:v 1 -c:v h264_qsv -pix_fmt nv12 -f null -
   ```
4. Enable in the studio:
   ```powershell
   $env:VIDEO_ENCODER = "h264_qsv"
   # Optional: $env:QSV_PRESET = "balanced"  # or fast / medium / slow
   python run.py
   ```

### Linux (Ubuntu / Debian)
1. Install Intel media drivers and FFmpeg:
   ```bash
   sudo apt update && sudo apt install -y ffmpeg intel-media-va-driver-non-free vainfo libmfx1
   ls -la /dev/dri/renderD128
   ```
2. Verify QuickSync (`h264_qsv`):
   ```bash
   ffmpeg -hide_banner -f lavfi -i color=c=black:s=128x128:r=30:d=0.1 -frames:v 1 -c:v h264_qsv -pix_fmt nv12 -f null -
   ```
3. Run with:
   ```bash
   VIDEO_ENCODER=h264_qsv python3 run.py
   ```

*(Switching `VIDEO_ENCODER` between `libx264` and `h264_qsv` automatically updates the long-form segment cache key in `core/editor_longform.py` so mixed-encoder cached segments are never spliced together.)*

---

## 2. OpenVINO Intel GPU Video Generation (`core/openvino_video.py`)

This repo already supports Intel GPU execution for optional local LTX-Video generation:

```bash
pip install openvino-genai numpy
export OPENVINO_DEVICE=GPU
export OPENVINO_LTX_MODEL_DIR=/path/to/exported-ltx-video-openvino
# Optional safety fallback if GPU runtime is absent:
# export OPENVINO_ALLOW_CPU_FALLBACK=false
```

---

## 3. System RAM Guidance (Iris Xe Uses Shared Memory)

Intel Iris Xe shares system RAM with the CPU (no dedicated VRAM):

- **8 GB RAM:** Python studio pipeline, maps, charts, audio mixing, FFmpeg QSV encoding for Shorts & short documentaries.
- **16 GB RAM:** Comfortable for Remotion + Chromium, Manim (light/medium scenes), single speech/ASR model runs, and long-form QSV assembly.
- **24–32 GB+ RAM:** Recommended if running Chatterbox TTS + faster-whisper + Wav2Vec2 CTC / ECAPA or complex Blender 3D scenes locally.

---

## 4. Optional Self-Hosted GitHub Actions Runner

To let real CI jobs use your Iris Xe machine (only on **private** repos — never attach a self-hosted runner to a public repo accepting untrusted PRs):

1. In GitHub: **Settings → Actions → Runners → New self-hosted runner**.
2. Install and register the runner on your local machine with label e.g. `intel-iris-xe`.
3. Install Python 3.11, FFmpeg (with `h264_qsv`), and Intel drivers on that machine.
4. Set `VIDEO_ENCODER=h264_qsv` (and optionally `OPENVINO_DEVICE=GPU`) in the runner environment.
5. Do **not** weaken any QA gates, and keep `production_privacy_status: "private"`.
