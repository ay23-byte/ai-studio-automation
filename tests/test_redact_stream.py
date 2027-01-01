"""Tests for the streaming credential redactor used by CI transcript artifacts."""
from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import redact_stream  # noqa: E402

# Real-looking shapes only: these are the patterns core.llm.redact is built to catch, not live secrets.
SAMPLES = (
    ("Authorization: Bearer sk-abcDEF0123456789abcDEF", "sk-abcDEF0123456789abcDEF"),
    ("https://api.groq.com/openai/v1?key=gsk_AAAAAAAAAAAAAAAA11111111", "gsk_AAAAAAAAAAAAAAAA11111111"),
    ("openai key: sk-proj-abcdefghijklmnopqrstuvwx", "sk-proj-abcdefghijklmnopqrstuvwx"),
)


def _run(lines: tuple[str, ...]) -> str:
    out = io.StringIO()
    redact_stream.redact_stream(io.StringIO("\n".join(lines) + "\n"), out, _redact)
    return out.getvalue()


def _redact(text: str) -> str:
    from core.llm import redact
    return redact(text)


def test_credential_shapes_never_survive_the_filter() -> None:
    transcript = _run(tuple(sample for sample, _ in SAMPLES))
    for _line, secret in SAMPLES:
        assert secret not in transcript, f"{secret!r} leaked into the persisted log"
    assert transcript.count("[REDACTED]") >= len(SAMPLES)


def test_benign_lines_are_preserved_verbatim_in_order() -> None:
    """A log that reorders or swallows lines is useless for triage; only credentials may change."""
    plain = ("stage=research ok", "chapter 3 synthesized", "", "final package PASS")
    transcript = _run(plain)
    assert transcript.split("\n")[:-1] == list(plain)


def test_a_broken_redactor_cannot_crash_the_step_or_drop_lines() -> None:
    """The filter sits inside a build pipeline: raising here would fail a good build and hide its log."""
    def exploding(text: str) -> str:
        raise RuntimeError("redactor is broken")

    out = io.StringIO()
    count = redact_stream.redact_stream(io.StringIO("alpha\nbeta\n"), out, exploding)
    assert count == 2
    assert out.getvalue().split("\n")[:2] == ["alpha", "beta"]


def test_the_cli_filters_stdin_and_exits_zero() -> None:
    script = ROOT / "scripts" / "redact_stream.py"
    proc = subprocess.run(
        [sys.executable, str(script)], input="token=gsk_ZZZZZZZZZZZZ22222222 done\n",
        capture_output=True, text=True, cwd=str(ROOT),
        env={"PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin", "HOME": str(Path.home())}, check=False)
    assert proc.returncode == 0, proc.stderr[-400:]
    assert "gsk_ZZZZZZZZZZZZ22222222" not in proc.stdout
    assert "done" in proc.stdout


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
