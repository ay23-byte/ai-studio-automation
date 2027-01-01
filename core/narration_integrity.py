"""Checks for the relationship between narration bytes, text and a synthesis report.

These local hashes detect accidental changes between stages, not a malicious
writer who can alter both artifacts and records. A signal screen does not
recognise words, prove that audio is speech, or substitute for human listening.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from core.review_contract import sha256_file


def regular_file(path, label):
    """Require a non-empty, non-symlinked file before hashing or copying it."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"{label} must not be a symbolic link.")
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError(f"{label} is missing or empty: {path}")
    return path


def narration_identity(audio_path, report_path, text, *, label="Scene narration",
                       language=None, phrase_count=None):
    """Verify a synthesis report describes these exact audio and requested text.

    Optional language and phrase count checks are useful when the caller knows
    the original voice-stage request. None of these checks establishes what was
    actually spoken or that the provider performed an honest synthesis.
    """
    audio = regular_file(audio_path, f"{label} audio")
    report_path = regular_file(report_path, f"{label} synthesis report")
    raw = report_path.read_bytes()
    try:
        report = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"{label} synthesis report is invalid.") from exc
    if not isinstance(report, dict):
        raise ValueError(f"{label} synthesis report is not an object.")
    text_hash = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
    audio_hash = sha256_file(audio)
    screen = report.get("signal_screen")
    try:
        positive = (screen.get("minimum_phrase_non_silent_seconds"), screen.get("assembled_non_silent_seconds"),
                    report.get("assembled_duration_seconds")) if isinstance(screen, dict) else ()
        complete_screen = (isinstance(screen, dict) and screen.get("version") == 1
                           and type(screen.get("phrase_count")) is int and screen["phrase_count"] > 0
                           and len(positive) == 3 and all(type(value) in (int, float)
                               and math.isfinite(value) and value > 0 for value in positive))
    except (ValueError, TypeError, OverflowError):
        complete_screen = False
    wrong_language = (language is not None and
                      str(report.get("language") or "").strip().lower() != str(language).strip().lower())
    wrong_count = (phrase_count is not None and
                   (type(phrase_count) is not int or phrase_count <= 0 or
                    not isinstance(screen, dict) or screen.get("phrase_count") != phrase_count))
    if (not complete_screen or report.get("audio_sha256") != audio_hash or report.get("text_sha256") != text_hash
            or wrong_language or wrong_count):
        raise ValueError(f"{label} synthesis evidence does not match its audio, text or request; rebuild it.")
    return {"audio_sha256": audio_hash, "report_sha256": hashlib.sha256(raw).hexdigest(),
            "text_sha256": text_hash}, report
