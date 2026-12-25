#!/usr/bin/env python3
"""Persist bounded JSON build evidence to the automation-state branch.

CI artifacts and job logs sit on hosts this workspace cannot reach
(`*.blob.core.windows.net` egress is blocked), so a failed or finished
build was previously auditable only through check-run annotations. This
script copies a bounded, explicitly allowlisted set of small JSON evidence
files from the newest ``build/job_*`` directory into ``state/evidence/``,
where the existing ``persist_state.py save`` step commits them to the
orphan ``automation-state`` branch. The branch is readable from any
sandbox with GitHub access, so the engineering ledger can cite exact
measured evidence instead of run conclusions alone.

Guarantees:
* explicit allowlist only — no media, no databases, no checkpoints;
* every file is secret-scanned (core.llm.redact) and skipped fail-closed
  if a credential-shaped string survives redaction;
* per-file and total size bounds;
* never raises for missing builds: evidence is best-effort and must not
  break a production build.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Explicit allowlist: measured production evidence only. Anything not listed
# here is never persisted, regardless of size or name. News builds store
# their evidence flat in the rendered-output directory (core/news_short_production.py),
# the Shorts/long-form checkpoints store it in build/job_<id>/ (core/jobs.py).
ALLOWLIST = (
    "script.json",
    "voice_timings.json",
    "scene_timing.json",
    "gate.json",
    "narration_synthesis_report.json",
    "package_audit.json",
    "reproducibility_manifest.json",
    "production_scorecard.json",
    "repair/repair_report.json",
    "audio_production_report.json",
    "production_manifest.json",
    "visual_style_bible.json",
)

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 12
MAX_TOTAL_BYTES = 8 * 1024 * 1024

# Fail-closed credential shapes. core.llm.redact removes most of these; if a
# pattern still matches after redaction the file is skipped, not persisted.
_SECRET_PATTERN = re.compile(
    r"AIza[0-9A-Za-z_\-]{20,}|ya29\.[0-9A-Za-z_\-]+|sk-[0-9A-Za-z]{20,}"
    r"|gh[pousr]_[0-9A-Za-z]{20,}|xox[baprs]-[0-9A-Za-z\-]{10,}"
    r"|AKIA[0-9A-Z]{16}|Bearer\s+[0-9A-Za-z._\-]{20,}",
    re.IGNORECASE,
)


def _redact(text: str) -> str:
    try:
        from core.llm import redact
        return redact(text)
    except Exception:
        return _SECRET_PATTERN.sub("[REDACTED]", text)


def newest_job_dir(build_root: Path) -> Path | None:
    """The ``job_*`` directory whose checkpoint completed most recently.

    Directory mtimes are tick-rounded and tie for jobs created in the same
    instant; the checkpoint's own mtime is the meaningful discriminator (it
    records the last completed build stage).
    """
    if not build_root.is_dir():
        return None
    candidates = [p for p in build_root.iterdir()
                  if p.is_dir() and p.name.startswith("job_")
                  and (p / "checkpoint.json").is_file()]
    if not candidates:
        return None
    return max(candidates,
               key=lambda p: (p / "checkpoint.json").stat().st_mtime)


def collect(build_dir: Path, run_id: str, pipeline: str, state_dir: Path) -> dict:
    """Copy allowlisted JSON evidence into the state tree; return the index."""
    destination = state_dir / "evidence" / pipeline / run_id
    rows, skipped, total = [], [], 0
    destination.mkdir(parents=True, exist_ok=True)
    for relative in ALLOWLIST:
        source = build_dir / relative
        if len(rows) >= MAX_FILES or total >= MAX_TOTAL_BYTES:
            skipped.append({"path": relative, "reason": "budget_exhausted"})
            continue
        if not source.is_file():
            skipped.append({"path": relative, "reason": "missing"})
            continue
        if source.stat().st_size > MAX_FILE_BYTES:
            skipped.append({"path": relative, "reason": "too_large",
                            "bytes": source.stat().st_size})
            continue
        try:
            raw = source.read_text(encoding="utf-8")
            json.loads(raw)  # reject non-JSON or truncated documents
        except (OSError, ValueError) as exc:
            skipped.append({"path": relative, "reason": f"unreadable:{type(exc).__name__}"})
            continue
        redacted = _redact(raw)
        if _SECRET_PATTERN.search(redacted):
            # Fail closed: never persist a document that still looks like it
            # carries a credential, even one the redactor could not normalize.
            skipped.append({"path": relative, "reason": "secret_shape_survived_redaction"})
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(redacted, encoding="utf-8")
        total += len(redacted.encode("utf-8"))
        rows.append({"path": relative,
                     "bytes": len(redacted.encode("utf-8")),
                     "sha256": hashlib.sha256(redacted.encode("utf-8")).hexdigest()})
    index = {
        "pipeline": pipeline,
        "run_id": run_id,
        "job_dir": build_dir.name,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "persisted": rows,
        "skipped": skipped,
        "persisted_bytes": total,
    }
    index["sha256"] = hashlib.sha256(
        json.dumps(index, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    (destination / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pipeline", required=True, choices=["shorts", "news", "longform"])
    parser.add_argument("--layout", default="job", choices=["job", "flat"],
                        help="job: newest build/job_* checkpoint dir; flat: --build-root itself (news renders)")
    parser.add_argument("--build-root", type=Path, default=ROOT / "build")
    parser.add_argument("--state-dir", type=Path,
                        default=Path(os.getenv("AI_STUDIO_STATE_DIR") or ROOT / "state"))
    parser.add_argument("--run-id",
                        default=os.getenv("GITHUB_RUN_ID") or time.strftime("%Y%m%d-%H%M%S"))
    args = parser.parse_args()

    if args.layout == "flat":
        if not args.build_root.is_dir():
            print(f"::warning title=Evidence not persisted::{args.build_root} does not exist")
            return 0
        build_dir = args.build_root
    else:
        build_dir = newest_job_dir(args.build_root)
        if build_dir is None:
            print(f"::warning title=Evidence not persisted::no job build dir under {args.build_root}")
            return 0
    index = collect(build_dir, str(args.run_id), args.pipeline, args.state_dir)
    print(json.dumps({"persisted": len(index["persisted"]),
                      "skipped": len(index["skipped"]),
                      "destination": str(Path(args.state_dir) / "evidence" / args.pipeline / str(args.run_id))}))
    for row in index["skipped"]:
        print(f"evidence: skipped {row['path']} ({row['reason']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
