"""Pinned, offline Qwen3-ASR in an isolated process; no reference-text input.

Qwen's tested transformers version conflicts with the production voice
environment. Keep the worker alive within a case, with bounded IPC and
failure on invalid output, process death or timeout.
"""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
import queue
import subprocess
import threading

QWEN_MODEL = "Qwen/Qwen3-ASR-1.7B"
QWEN_REVISION = "7278e1e70fe206f11671096ffdd38061171dd6e5"
QWEN_ID = QWEN_MODEL + "@" + QWEN_REVISION


class Decoder:
    def __init__(self, executable, model, language=None):
        if language not in {None, "Hindi", "English"}:
            raise ValueError("Unsupported fixed Qwen decoder language")
        model = Path(model).resolve()
        if not model.is_dir() or model.name != QWEN_REVISION:
            raise ValueError("Pinned local Qwen3-ASR snapshot required")
        exe = Path(executable).absolute()
        if not exe.is_file():
            raise ValueError("Isolated Qwen ASR interpreter required")
        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                   HF_HUB_DISABLE_TELEMETRY="1", PYTHONUNBUFFERED="1", OMP_NUM_THREADS="4")
        self.proc = subprocess.Popen(
            [str(exe), str(Path(__file__).with_name("narration_qwen_worker.py")), str(model), language or "auto"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
            text=True, encoding="utf-8", bufsize=1, env=env)
        self.lock = threading.Lock()
        self.responses = queue.Queue(maxsize=1)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        atexit.register(self.close)
        try:
            if self._response(300) != {"ready": QWEN_ID, "language":language or "auto"}:
                raise RuntimeError("Wrong Qwen ASR worker identity")
        except Exception:
            self.close()
            raise

    def _read(self):
        try:
            for line in iter(lambda: self.proc.stdout.readline(65537), ""):
                if len(line) > 65536 or not line.endswith("\n"):
                    self.responses.put(RuntimeError("Invalid Qwen ASR response size"))
                    return
                self.responses.put(json.loads(line))
            self.responses.put(RuntimeError("Qwen ASR worker closed"))
        except Exception:
            self.responses.put(RuntimeError("Malformed Qwen ASR response"))

    def _response(self, limit):
        try:
            response = self.responses.get(timeout=limit)
        except queue.Empty:
            raise TimeoutError("Qwen ASR worker timed out") from None
        if isinstance(response, Exception):
            raise response
        return response

    def transcribe(self, audio, language=None):
        if language not in {None, "Hindi", "English"}:
            raise ValueError("Unsupported Qwen decoder language")
        audio = Path(audio).resolve()
        if not audio.is_file():
            raise ValueError("Missing Qwen ASR input audio")
        with self.lock:
            try:
                if self.proc.poll() is not None:
                    raise RuntimeError("Qwen ASR worker exited")
                # Only an audio path (and an allowlisted decode language) is
                # sent. No expected text, prompt or score.
                payload = {"audio": str(audio)}
                if language:
                    payload["language"] = language
                self.proc.stdin.write(json.dumps(payload, ensure_ascii=False)+"\n")
                self.proc.stdin.flush()
                response = self._response(180)
                if (not isinstance(response, dict) or set(response) != {"text", "language"}
                        or not isinstance(response["text"], str) or len(response["text"]) > 16000
                        or not isinstance(response["language"], str)):
                    raise RuntimeError("Invalid Qwen ASR evidence")
                return response["text"], response["language"]
            except Exception:
                self.close()
                raise

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        for pipe in (self.proc.stdin, self.proc.stdout):
            if pipe and not pipe.closed:
                pipe.close()


_active = None


@lru_cache(maxsize=1)
def _decoder(executable, model):
    # One auto worker per (interpreter, model); decode language is routed
    # per request, so script-alternating phrases never respawn the model.
    global _active
    if _active is not None:
        _active.close()
    _active = Decoder(executable, model)
    return _active


def close_worker():
    global _active
    if _active is not None:
        _active.close()
        _active = None
    _decoder.cache_clear()


def transcribe(audio, model, *, language=None):
    executable = os.environ.get("STUDIO_QWEN_ASR_PYTHON", "")
    if not executable:
        raise ValueError("Qwen ASR isolated interpreter not configured")
    return _decoder(executable, str(Path(model).resolve())).transcribe(audio, language=language)
