#!/usr/bin/env python3
"""TEMPORARY diagnostic: run the fixed rendered review on one real build artifact.

Deleted together with ``.github/workflows/diag-review-fix.yml`` once
``docs/audit/diag-review-fix-47817243073.txt`` has been read. It makes no upload and no
provider call: the clip reviewer is stubbed because the release decision is what is
being measured, not the model.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import rendered_release_review as reviewer
from core import review_contract as contract


def stub_reviewer(clip, data):
    return {"scenes": {scene["scene_id"]: {
        name: {"status": "PASS", "observation": "Stubbed reviewer for the diagnostic."}
        for name in reviewer.CHECKS} for scene in data["scenes"]}, "claims": {}}


def main() -> int:
    evidence = Path("evidence")
    evidence.mkdir(exist_ok=True)
    packages = [Path(path) for path in contract.find_packages("artifact")]
    print("## 1. review_render on the real package (clip reviewer stubbed)")
    print()
    print("packages found:", len(packages), [str(path) for path in packages])
    receipt = reviewer.review_render(packages[0], evidence / "rendered_review.json", ask=stub_reviewer)
    summary = {key: receipt.get(key) for key in ("passed", "error", "unverifiable_sources",
                                                "unverifiable_rights_pages", "source_tier_verification")}
    print(json.dumps(summary, indent=2)[:6000])

    print()
    print("## 2. release_review_package.py --check-only")
    command = [sys.executable, "scripts/release_review_package.py", "--artifact-root", "artifact",
               "--rendered-review", "evidence/rendered_review.json", "--automated-review", "--check-only",
               "--mode", "daily_news", "--source-run-id", "47817243073",
               "--build-commit", "a8c90a728443bc78d9af0e75e93d9fc5707e2a12", "--report-dir", "evidence"]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=1800)
    (evidence / "cli.log").write_text(completed.stdout + completed.stderr, encoding="utf-8")
    print("exit_code=", completed.returncode, sep="")
    print("\n".join((completed.stdout + completed.stderr).splitlines()[-40:]))

    print()
    print("## 3. scripts/release_blocked.py (how the workflow reads that exit code)")
    classifier = subprocess.run([sys.executable, "scripts/release_blocked.py", "--report",
                                "evidence/release_report.json"], capture_output=True, text=True)
    print(classifier.stdout.strip() or classifier.stderr.strip())
    print("classifier_exit_code=", classifier.returncode, sep="")

    print()
    print("## 4. The validate suite that failed on this branch (real FFmpeg)")
    smoke = subprocess.run([sys.executable, "-m", "pytest", "tests/test_review_release_e2e.py",
                            "tests/test_local_review.py", "tests/test_v2_real_review_e2e.py",
                            "-q", "-rs"], capture_output=True, text=True, timeout=2400)
    (evidence / "smoke.log").write_text(smoke.stdout + smoke.stderr, encoding="utf-8")
    print("smoke_exit_code=", smoke.returncode, sep="")
    print("\n".join((smoke.stdout + smoke.stderr).splitlines()[-60:]))

    print()
    print("## 5. Blocking checks in the report")
    report = json.loads((evidence / "release_report.json").read_text(encoding="utf-8"))
    print("allowed:", report.get("allowed"), "| outcome:", report.get("outcome"))
    for check in report.get("checks") or []:
        print(f"- {check.get('name')}: {check.get('status')} :: {str(check.get('detail'))[:300]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
