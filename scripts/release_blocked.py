#!/usr/bin/env python3
"""Say whether a release report records a review refusal or a real failure.

``scripts/release_review_package.py`` exits 2 both when the automated review cannot
certify a package and when its input is unusable. For the unattended private release
those are different things: refusing to certify a package is a legitimate outcome
(nothing is uploaded, a human reviews), while a missing or malformed artifact is a
broken release that must stay visible.

Exit codes: 0 the report records a review refusal; 1 it does not (a real failure);
2 the report is missing or unreadable.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def review_refused(report: dict) -> bool:
    """True when the report blocks the release on the automated review itself."""
    if not isinstance(report, dict):
        return False
    if report.get("allowed") is not False or report.get("outcome") != "blocked":
        return False
    for check in report.get("checks") or []:
        if (isinstance(check, dict) and check.get("name") == "automated review"
                and str(check.get("status") or "").upper() in {"BLOCKED", "FAIL"}):
            return True
    return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", required=True, help="release_report.json written by the review step")
    args = parser.parse_args(argv)
    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Release report is unavailable ({type(exc).__name__}); treating this as a failed release.")
        return 2
    if review_refused(report):
        print("The automated review refused to certify this package; nothing was uploaded.")
        return 0
    print("The release failed for a reason other than the automated review; it stays a failure.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
