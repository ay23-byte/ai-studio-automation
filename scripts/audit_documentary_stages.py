"""Run the six-stage documentary readiness audit.

Usage:
  python scripts/audit_documentary_stages.py --build-dir build/job_123
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.documentary_stage_gates import audit_documentary_stages


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", required=True, type=Path)
    parser.add_argument("--minimum-minutes", type=float, default=18.0)
    parser.add_argument("--maximum-minutes", type=float, default=30.0)
    parser.add_argument("--max-stock-ratio", type=float, default=0.65)
    args = parser.parse_args()
    report = audit_documentary_stages(
        args.build_dir,
        minimum_minutes=args.minimum_minutes,
        maximum_minutes=args.maximum_minutes,
        max_stock_ratio=args.max_stock_ratio,
    )
    print(json.dumps({
        "status": report["status"],
        "passed_stage_count": report["passed_stage_count"],
        "blocked_stages": report["blocked_stages"],
    }, indent=2))
    print(f"Report: {args.build_dir / 'documentary_production_readiness.json'}")
    return 0 if report["status"] == "PRODUCTION_READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
