#!/usr/bin/env python3
"""Summarize rejected generation issue codes, without printing the candidate text.

The complete, unapproved candidate and report are in the retention-limited
build artifact. These annotations contain only validated codes and identifiers;
they are not a diagnosis, factual verification or permission to publish.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path


_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")


def _identifier(value) -> str:
    text = str(value or "")
    return text if _IDENTIFIER.fullmatch(text) else ""


def summarize(directory: Path, *, limit: int = 20) -> list[str]:
    paths = list(Path(directory).glob("run-*/attempt-*.json"))
    try:
        paths.sort(key=lambda path: (path.stat().st_mtime_ns, path.name))
    except OSError:
        return []
    for path in reversed(paths):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            continue
        if not isinstance(payload, dict) or payload.get("status") != "REJECTED_NOT_FOR_RELEASE":
            continue
        report = payload.get("claim_integrity")
        attempt = payload.get("attempt")
        attempt = str(attempt) if type(attempt) is int and attempt > 0 else "unknown"
        stage = _identifier(payload.get("failed_stage")) or "unknown"
        if not isinstance(report, dict) or not isinstance(report.get("issues"), list):
            return [f"Rejected candidate: attempt {attempt}, stage {stage}; claim-integrity report unavailable. "
                    "See the diagnostic artifact; no release is authorized."]
        issues = report["issues"]
        errors = [item for item in issues if isinstance(item, dict) and item.get("severity") == "error"]
        lines = [f"Rejected candidate: attempt {attempt}, stage {stage}; {len(errors)} claim-integrity "
                 "errors recorded. See the diagnostic artifact; no release is authorized."]
        for issue in errors[:max(0, limit)]:
            code = _identifier(issue.get("code")) or "unknown"
            parts = [f"Issue code: {code}"]
            section = issue.get("section_index")
            if type(section) is int and section > 0:
                parts.append(f"section {section}")
            for key, label in (("claim_id", "claim"), ("source_id", "source")):
                value = _identifier(issue.get(key))
                if value:
                    parts.append(f"{label} {value}")
            lines.append(" | ".join(parts))
        if len(errors) > limit:
            lines.append(f"{len(errors) - limit} additional issues are in the diagnostic artifact.")
        return lines
    return []


def language_repair_failures(directory: Path) -> list[str]:
    """Summarize why every configured language-repair provider was rejected.

    The details are written by ``_try_longform_language_fallback`` (already
    redacted through ``llm.redact``) because job logs are not readable from
    every environment; the annotation is the only channel that always is.
    """
    path = Path(directory) / "language-repair-failures.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, dict):
        return []
    language = str(payload.get("language") or "unknown")
    error = str(payload.get("error") or "")[:400]
    failures = payload.get("failures")
    lines = [f"Language repair for {language} failed everywhere. Validation: {error}"]
    if isinstance(failures, list):
        for entry in failures[:8]:
            lines.append(f"Provider rejection: {str(entry)[:400]}")
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--directory", type=Path, default=Path("build/longform-generation-diagnostics"))
    args = parser.parse_args(argv)
    try:
        lines = summarize(args.directory)
        if not lines:
            print("No rejected, parsed long-form candidate was retained in this run.")
        lines.extend(language_repair_failures(args.directory))
        for line in lines:
            if os.getenv("GITHUB_ACTIONS"):
                message = line.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
                print(f"::warning title=Unapproved generation diagnostic::{message}")
            else:
                print(line)
    except Exception as exc:  # annotations cannot change a build outcome
        print(f"Generation diagnostics could not be summarized ({type(exc).__name__}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
