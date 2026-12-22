"""Bounded, isolated launcher for the built-in declarative renderer.

No model-generated Python is executed. The child is the fixed repository
module, and the scene is a strictly validated JSON data file.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from core.code_video_v3 import validate

_ALLOWED_ENV = ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR",
                "LANG", "TMPDIR", "TMP", "TEMP", "FFMPEG_BINARY", "FFPROBE_BINARY")
ROOT = Path(__file__).resolve().parents[1]




def _posix_preexec(timeout, memory_bytes, max_file_bytes):
    """Best-effort POSIX rlimits for the child (defense in depth).

    The wall-clock process-group kill in run_bounded_command is the primary
    control; CPU/file-size/address-space caps bound damage between polls.
    Each limit is applied independently so an OS refusal of one cap cannot
    break rendering on unusual hosts.
    """
    import resource

    def apply():
        cpu = int(timeout) * 4 + 60
        limits = [(resource.RLIMIT_CPU, (cpu, cpu + 5)),
                  (resource.RLIMIT_NOFILE, (1024, 4096))]
        if memory_bytes:
            limits.append((resource.RLIMIT_AS,
                           (int(memory_bytes), int(memory_bytes))))
        if max_file_bytes:
            limits.append((resource.RLIMIT_FSIZE,
                           (int(max_file_bytes), int(max_file_bytes))))
        for which, value in limits:
            try:
                resource.setrlimit(which, value)
            except (ValueError, OSError):
                pass

    return apply


def run_bounded_command(args, *, timeout, env, cwd, memory_bytes=None,
                        max_file_bytes=1 << 30):
    """Execute a fixed module under a bounded subprocess tree.

    Stdout/stderr are discarded to avoid unbounded memory consumption or
    leaking subprocess environment details into CI logs. ``memory_bytes``
    caps child address space where the backend's footprint is predictable
    (native renderer); heavyweight backends (Manim/Blender) pass None
    because their virtual-memory variance makes a hard cap flaky, and rely
    on the wall-clock/CPU/file-size bounds instead.
    """
    if type(timeout) not in (int, float) or not 1 <= timeout <= 900:
        raise ValueError("Invalid process timeout")
    kwargs = {"cwd": cwd, "env": env, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL}
    if os.name == "posix":
        kwargs["start_new_session"] = True
        kwargs["preexec_fn"] = _posix_preexec(timeout, memory_bytes,
                                              max_file_bytes)
    elif os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    with subprocess.Popen(args, **kwargs) as proc:
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            elif os.name == "nt":
                try:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=20, check=False)
                except (OSError, subprocess.SubprocessError):
                    pass
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=20)
            raise RuntimeError("Isolated renderer exceeded its time budget") from exc
        if code:
            raise RuntimeError(f"Isolated renderer exited with code {code}")

def run_native(scene, output, *, vertical=False, timeout=None):
    validate(scene)
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if timeout is None:
        timeout = min(900, max(90, int(scene["seconds"] * 15)))
    if type(timeout) not in (int, float) or not 1 <= timeout <= 900:
        raise ValueError("Invalid renderer timeout")
    scene_file = output.with_name(output.stem + ".scene.json")
    data = json.dumps(scene, ensure_ascii=False, allow_nan=False)
    if len(data.encode("utf-8")) > 16384:
        raise ValueError("Scene specification exceeds limit")
    args = [sys.executable, "-m", "core.code_video_v3", str(scene_file), str(output)]
    if vertical:
        args.append("--vertical")
    env = {key: os.environ[key] for key in _ALLOWED_ENV if key in os.environ}
    # Exclusive creation prevents concurrent renderers from overwriting or
    # unlinking another invocation’s input, including dangling symlinks.
    with scene_file.open("x", encoding="utf-8") as handle:
        try:
            handle.write(data)
        except BaseException:
            scene_file.unlink(missing_ok=True)
            raise
    try:
        # Native renderer footprint is measured (~150 MB VSZ with numpy/PIL);
        # 2 GiB leaves wide headroom while stopping allocation runaway.
        run_bounded_command(args, timeout=timeout, env=env, cwd=ROOT,
                            memory_bytes=2 << 30)
    finally:
        scene_file.unlink(missing_ok=True)
    if not output.is_file() or output.stat().st_size < 1000:
        raise RuntimeError("Isolated renderer produced no playable output")
    return output
