"""Optional Reverse API Engineer probe (V3 API-001 / Phase 2).

Reverse API Engineer is an engineering tool, not a production dependency. This probe reports whether
it is installed and at the pinned version. Production code never imports it, and every pipeline must
run when the probe reports ``not_installed``.

The probe runs only ``<binary> --version`` and ``<binary> --json-schema-version``. It never runs an
agent, never opens a browser and never uses credentials.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Mapping

PINNED_VERSION = "0.19.0"
PINNED_SCHEMA_VERSION = "1"
UPSTREAM = "https://github.com/kalil0321/reverse-api-engineer"
UPSTREAM_COMMIT = "6330142"
LICENSE = "MIT"
_VERSION = re.compile(r"version\s+(\d+\.\d+\.\d+)")


def _run(binary: str, flag: str, timeout: float) -> str:
    result = subprocess.run([binary, flag], capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{flag} exited {result.returncode}")
    return result.stdout.strip()


def probe(env: Mapping[str, str] | None = None, *, timeout: float = 15.0) -> dict:
    """Return the tool status. Never raises for a missing or broken installation."""
    source = os.environ if env is None else env
    binary = source.get("RAE_BIN") or shutil.which("reverse-api-engineer")
    base = {"tool": "reverse-api-engineer", "pinned_version": PINNED_VERSION, "license": LICENSE,
            "upstream": UPSTREAM, "upstream_commit": UPSTREAM_COMMIT, "production_dependency": False}
    if not binary:
        return {**base, "status": "not_installed", "installed_version": None, "schema_version": None}
    try:
        version_text = _run(binary, "--version", timeout)
        schema = _run(binary, "--json-schema-version", timeout)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return {**base, "status": "broken", "installed_version": None, "schema_version": None,
                "detail": type(exc).__name__}
    match = _VERSION.search(version_text)
    installed = match.group(1) if match else None
    if installed != PINNED_VERSION or schema != PINNED_SCHEMA_VERSION:
        status = "version_mismatch"
    else:
        status = "ready"
    return {**base, "status": status, "installed_version": installed, "schema_version": schema}
