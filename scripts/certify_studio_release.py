"""Inspect project release evidence and optionally read an existing private YouTube upload."""

import argparse
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", type=int, required=True)
    parser.add_argument("--job-id", type=int, required=True)
    parser.add_argument("--package-dir", type=Path, required=True)
    parser.add_argument("--commit", required=True, help="Full SHA recorded in the review package at build time.")
    parser.add_argument("--run-id", help="Expected workflow run ID, when available.")
    parser.add_argument("--live-readback", action="store_true", help="Read the existing YouTube upload without modifying it.")
    args = parser.parse_args()

    from core.production_evidence import certify

    if not all(1 <= value <= 2**63 - 1 for value in (args.project_id, args.job_id)):
        parser.error("Project and job IDs must be positive database identifiers.")
    try:
        with redirect_stdout(sys.stderr):
            report = certify(args.project_id, args.job_id, args.package_dir,
                             commit=args.commit, run_id=args.run_id, live_readback=args.live_readback)
    except (OSError, ValueError) as exc:
        print(f"Cannot collect release evidence: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(report["status"] == "blocked")


if __name__ == "__main__":
    raise SystemExit(main())
