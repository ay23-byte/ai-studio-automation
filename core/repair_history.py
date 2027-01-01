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
import time
from pathlib import Path

HISTORY_FILE = "repair_history.json"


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
        path = root / HISTORY_FILE
        try:
            history = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            history = []
        if not isinstance(history, list):
            history = []
        history.append(entry)
        path.write_text(json.dumps(history, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except Exception as exc:  # evidence must never break the build
        print(f"  repair history not recorded: {type(exc).__name__}: {exc}")
    return entry
