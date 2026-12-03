#!/usr/bin/env bash
# Install pinned CI media tools without relying on potentially stalled apt mirrors.
# Expects GitHub's Ubuntu x86_64 runner, Python 3.11, Node/npm and RUNNER_TEMP.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
: "${RUNNER_TEMP:?RUNNER_TEMP is required}"
: "${GITHUB_PATH:?GITHUB_PATH is required}"
bin_dir="$RUNNER_TEMP/studio-ci-media/bin"
mkdir -p "$bin_dir"
force="${CI_MEDIA_FORCE_INSTALL:-0}"

if [[ "$force" == 1 ]] || ! command -v ffmpeg >/dev/null 2>&1; then
  python -m pip install --only-binary=:all: --require-hashes \
    --retries 2 --timeout 30 -r "$root/scripts/ci/media-tools/requirements.txt"
  ffmpeg_binary="$(python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')"
  test -x "$ffmpeg_binary"
  ln -sf "$ffmpeg_binary" "$bin_dir/ffmpeg"
fi

if [[ "$force" == 1 ]] || ! command -v ffprobe >/dev/null 2>&1; then
  npm ci --prefix "$root/scripts/ci/media-tools" --ignore-scripts --no-audit --no-fund \
    --fetch-retries=2 --fetch-timeout=30000
  ffprobe_binary="$root/scripts/ci/media-tools/node_modules/@ffprobe-installer/linux-x64/ffprobe"
  test -f "$ffprobe_binary"
  chmod u+x "$ffprobe_binary"
  ln -sf "$ffprobe_binary" "$bin_dir/ffprobe"
fi

export PATH="$bin_dir:$PATH"
echo "$bin_dir" >> "$GITHUB_PATH"
command -v ffmpeg
command -v ffprobe
# sed consumes all output, avoiding a head/SIGPIPE failure under pipefail.
ffmpeg -version | sed -n '1p'
ffprobe -version | sed -n '1p'
