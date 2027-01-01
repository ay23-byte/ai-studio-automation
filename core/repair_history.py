"""Single cross-stage repair history for core production runs.

Mission §9.7 requires every autonomous repair to be recorded (stage,
defect, root cause, bounded strategy, outcome) and reviewable afterwards.
The v2 pipeline keeps ``qa/repair_history.json``; core runs previously
recorded repairs only inside per-stage reports (e.g.
``picture_repair_report.json``). This module gives core runs the same
single, append-only history file: ``repair_history.json`` in the run's
build directory.

Recording is best-effort evidence, never a gate: a failure to write the
history must not break the build that produced the repair.
"""
from __future__ import annotations

import json
import logging
import tempfile
import time
from pathlib import Path

from core.review_contract import write_json
from core.upload_guard import ReviewPackageBusy, review_package_lock

_LOG = logging.getLogger(__name__)
HISTORY_FILE = "repair_history.json"


def _read_history(path: Path) -> list:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    try:
        history = json.loads(data.decode("utf-8"))
        if isinstance(history, list):
            return history
    except ValueError:
        pass
    # Preserve the original bytes before restarting a malformed journal.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".",
                                     suffix=".corrupt", delete=False) as archive:
        archive.write(data)
    _LOG.warning("Malformed repair history archived locally. Inspect the run directory.")
    return []


def _append(path: Path, entry: dict) -> None:
    # Use a stable sibling lock because the JSON inode changes on replacement.
    deadline = time.monotonic() + 5
    while True:
        try:
            with review_package_lock(path):
                history = _read_history(path)
                history.append(entry)
                write_json(path, history)
            return
        except ReviewPackageBusy:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def record_repair(build_dir: Path | str, *, stage: str, defect: str,
                  root_cause: str, strategy: str, outcome: str,
                  **extra) -> dict:
    """Append one repair entry to ``<build_dir>/repair_history.json``.

    ``outcome`` is ``repaired`` (strategy fixed the defect), ``escalated``
    (bounded attempts exhausted — the run must surface it), or ``failed``
    (the strategy itself errored). Returns the entry that was recorded
    (or attempted).
    """
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "stage": str(stage),
        "defect": str(defect),
        "root_cause": str(root_cause),
        "strategy": str(strategy),
        "outcome": str(outcome),
    }
    entry.update(extra)
    try:
        root = Path(build_dir)
        root.mkdir(parents=True, exist_ok=True)
        _append(root / HISTORY_FILE, entry)
    except Exception as exc:  # Preserve the existing best-effort caller contract.
        _LOG.error("Repair history write failed (%s). Check storage and locks.",
                   type(exc).__name__)
    return entry
