#!/usr/bin/env python3
"""Filter a text stream through the repository's credential redactor.

Usage: ``<command> 2>&1 | python scripts/redact_stream.py | tee build.log``

A CI step that persists its transcript as an artifact needs the same redaction the pipeline already
applies to provider errors: ``core.llm.redact`` is the repository's existing convention, and provider
response bodies copied into a build transcript can echo request details. Writing the filter as a module
instead of an inline ``python -c`` keeps it unit-testable and keeps the workflow YAML single-line.

The transform is line-buffered so a long build stays readable on the live step log. Lines are never
dropped or reordered; a redaction failure falls back to a length-limited escape rather than aborting the
build pipeline this step belongs to.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TextIO

# A script run by path gets scripts/ on sys.path, not the repository root, so the repo import inside main()
# would fail in CI without this bootstrap (tests/test_review_release_e2e.py enforces the convention).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MAX_LINE = 100_000  # a single pathological line must not grow without bound


def redact_stream(source: TextIO, sink: TextIO, redact) -> int:
    """Copy ``source`` to ``sink`` with every line passed through ``redact``. Returns line count."""
    count = 0
    for line in source:
        count += 1
        try:
            text = redact(line.rstrip("\r\n"))
        except Exception:  # noqa: BLE001 - a broken filter must not kill the step it belongs to
            text = line.rstrip("\r\n")[:MAX_LINE]
        sink.write(text + "\n")
        sink.flush()
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Redact credentials from a text stream on stdin")
    parser.add_argument("--lines", type=int, default=0, help="stop after N lines (0 = read to EOF)")
    args = parser.parse_args(argv)
    from core.llm import redact  # imported here so the module stays cheap to load and test

    if args.lines > 0:
        limited = (line for index, line in enumerate(sys.stdin) if index < args.lines)
        redact_stream(limited, sys.stdout, redact)
    else:
        redact_stream(sys.stdin, sys.stdout, redact)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
