#!/usr/bin/env python3
"""Diagnose and repair a build directory's defects from the command line.

Reads the rendered artifact plus whatever the production left beside it, classifies every critical
finding into the defect taxonomy, applies the matching targeted repairs, re-runs independent QA, and
writes a structured report. It is the same entry point the pipelines use through
``scripts/build_with_recovery.py``, exposed for operators who need to see — and force — a recovery.

    python scripts/scene_repair.py build/job_41
    python scripts/scene_repair.py build/job_41 --dry-run --json-out recovery.json
    python scripts/scene_repair.py build/job_41 --video out/shorts_41.mp4 --attempts 3

Exit codes: 0 nothing blocking remains, 1 defects survived repair (publishing is blocked),
2 the tool itself could not run. Exit 0 with ``revalidated: false`` never happens: an unmeasured
repair is reported as failure, because the point of this script is the truth, not a green line.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.scene_repair import (DEFECT_CLASSES, STAGES, downstream,  # noqa: E402
                              recover_build, stage_checkpoint)


def _verdict_line(report: dict) -> str:
    counts = report.get("counts") or {}
    return (f"RECOVERY status={report.get('status', 'DONE')} "
            f"classified={counts.get('classified', 0)} repaired={counts.get('repaired', 0)} "
            f"deferred={counts.get('deferred', 0)} permanent={counts.get('permanent', 0)} "
            f"publishable={report.get('publish_allowed')} revalidated={report.get('revalidated')}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("package", nargs="?", help="the build directory (e.g. build/job_41)")
    parser.add_argument("--video", default=None, help="artifact to repair (default: discovered in the package)")
    parser.add_argument("--scene", type=Path, default=None, help="JSON file holding the scene list")
    parser.add_argument("--attempts", type=int, default=None, help="repair attempts per defect (default: env or 2)")
    parser.add_argument("--dry-run", action="store_true",
                        help="classify and plan only; write no artifacts, invalidate no caches")
    parser.add_argument("--error", default=None, help="classify a build error line as well as the artifact")
    parser.add_argument("--checkpoint", action="store_true",
                        help="print the stage checkpoint resume point instead of repairing")
    parser.add_argument("--taxonomy", action="store_true", help="print the defect taxonomy and exit")
    parser.add_argument("--json-out", default=None, help="also write the full report here")
    parser.add_argument("--quiet", action="store_true", help="only print the verdict line")
    args = parser.parse_args(argv)

    if args.taxonomy:
        print(f"{'class':24} {'stage':10} {'recovers':9} {'strategy':26} root cause")
        for class_id, spec in DEFECT_CLASSES.items():
            print(f"{class_id:24} {spec.stage:10} {str(spec.recoverable):9} {spec.strategy or '-':26} "
                  f"{spec.root_cause[:70]}")
        print("\nstage graph (each stage invalidates):")
        for stage in STAGES:
            print(f"  {stage:10} -> {', '.join(sorted(downstream({stage}))) or '(nothing)'}")
        return 0

    if not args.package:
        parser.error("a build directory is required unless --taxonomy is used")
    root = Path(args.package)
    if not root.is_dir():
        if args.error:
            # Diagnosing a build that died before creating a job directory is the common case, so the
            # report goes somewhere rather than the tool refusing to answer the question asked.
            root.mkdir(parents=True, exist_ok=True)
        else:
            print(f"::error::no build directory at {root}", file=sys.stderr)
            return 2

    if args.checkpoint:
        verdict = stage_checkpoint(root)
        print(json.dumps(verdict, indent=1, sort_keys=True))
        print(f"resume from: {verdict.get('resume_from') or 'nothing (all stages complete)'}")
        return 0

    try:
        report = recover_build(root, video=args.video, scene_file=args.scene, build_error=args.error,
                               limit=args.attempts, dry_run=args.dry_run,
                               notes=lambda message: print(f"[repair] {message}", file=sys.stderr))
    except Exception as exc:  # a crash in the tool is exit 2, never a silent success
        print(f"::error::scene repair could not run: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=1, sort_keys=True, default=str), encoding="utf-8")

    if not args.quiet:
        for defect in report.get("defects") or []:
            where = f" [{defect['scene_id']}]" if defect.get("scene_id") else ""
            print(f"{defect['class']:24} {defect['status']:9} gate={defect['gate']}{where} "
                  f"attempts={defect['attempts']} {defect['message'][:88]}")
            if defect.get("detail"):
                print(f"{'':24} -> {defect['detail'][:150]}")
        if report.get("planned"):
            for row in report["planned"]:
                print(f"planned: {row['class']} on {row.get('scene_id') or 'the artifact'} "
                      f"-> {row['strategy'] or '(no strategy)'} (not executed)")
        if report.get("invalidated_stages"):
            print(f"invalidated stages: {', '.join(report['invalidated_stages'])}")
        if report.get("artifacts_changed"):
            written = []
            for raw in report["artifacts_changed"]:
                try:
                    written.append(str(Path(raw).relative_to(root)))
                except ValueError:
                    written.append(Path(str(raw)).name)
            print(f"artifacts written: {', '.join(sorted(set(written)))}")
        if report.get("artifacts_replaced"):
            for row in report["artifacts_replaced"]:
                print(f"replaced: {row.get('to')} <- {row.get('from')} ({row.get('purpose')})")
        for blocker in report.get("remaining_blockers") or []:
            where = blocker.get("scene_id") or "the artifact"
            detail = str(blocker.get("detail") or blocker.get("root_cause") or "")
            print(f"::error::{blocker['class']} on {where} after {blocker.get('attempts', 0)} "
                  f"attempt(s): {detail} | next: {blocker.get('action')}", file=sys.stderr)
    print(_verdict_line(report))

    if report.get("qa_status") == "UNAVAILABLE":
        print(f"::error::independent QA could not run: {report.get('reason')}", file=sys.stderr)
        return 2
    if report.get("planned"):
        return 0                      # the plan itself succeeded; nothing was expected to change
    if report.get("remaining_blockers"):
        return 1
    if not report.get("revalidated") and not args.dry_run and (report.get("counts") or {}).get("classified"):
        print("::error::repairs were applied but independent revalidation did not run; "
              "the artifact is not certified", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
