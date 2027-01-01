"""Opt-in, explicitly unapproved diagnostics for rejected long-form drafts.

Generation happens before a job directory exists. These records are for
investigation, never a review package or permission to render/publish. They
contain generated narration and source leads, so artifact access and retention
should be treated accordingly. Provider prompts and environment values are not
collected; basic credential-like values are redacted, not guaranteed scrubbed.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

_SECRET_KEY = re.compile(r"(token|secret|password|api_?key|credential|authorization)", re.I)


def _redacted(value: Any) -> Any:
    from core.llm import redact

    if isinstance(value, dict):
        return {key: ("[REDACTED]" if _SECRET_KEY.search(str(key)) else _redacted(item))
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redacted(item) for item in value]
    return redact(value) if isinstance(value, str) else value


class RejectedLongformRecorder:
    """Write separate attempts in a unique generation directory when enabled."""

    def __init__(self, directory: str | Path | None):
        self.root = Path(directory).expanduser() / f"run-{uuid.uuid4().hex}" if directory else None

    def record(self, candidate: dict, attempt: int, stage: str, error: Exception) -> None:
        if self.root is None:
            return
        # Never let diagnostic failure hide or replace the original gate failure.
        temporary = None
        try:
            if type(attempt) is not int or attempt < 1 or not re.fullmatch(r"[a-z0-9_]{1,40}", stage):
                raise ValueError("Invalid diagnostic attempt or stage.")
            from core.claim_integrity import analyze_claim_integrity

            report = getattr(error, "report", None)
            if not isinstance(report, dict):
                try:
                    report = analyze_claim_integrity(candidate)
                except Exception as exc:  # a malformed candidate may not be analysable
                    report = {"status": "unavailable", "error_type": type(exc).__name__}
            payload = _redacted({
                "schema_version": 1,
                "status": "REJECTED_NOT_FOR_RELEASE",
                "attempt": attempt,
                "failed_stage": stage,
                "error_type": type(error).__name__,
                "error": str(error)[:8000],
                "candidate": candidate,
                "claim_integrity": report,
                "source_text_audit": getattr(error, "source_audit", None),
            })
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            # Restrictive permissions and atomic rename avoid publishing a
            # half-written report if the process is interrupted.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root,
                                             prefix=".writing-", delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
                handle.write("\n")
            os.replace(temporary, self.root / f"attempt-{attempt:02d}-{stage}.json")
            print(f"Rejected long-form candidate retained for diagnosis (attempt {attempt}, {stage}).")
        except Exception as exc:  # diagnostic I/O or redaction must not change validation
            print(f"Could not retain rejected long-form diagnostics ({type(exc).__name__}).")
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
