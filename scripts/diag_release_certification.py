#!/usr/bin/env python3
"""TEMPORARY diagnostic: why did the automated review refuse the fresh daily Short?

Runs the real rendered review (real Gemini call) and the real release evaluation on the
artifact of one build run, and prints verdicts, truncated observations, quote-match results
and the check table. Uploads nothing, publishes nothing.

Deleted together with its workflow once the report has been read.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import rendered_release_review as reviewer  # noqa: E402
from core import review_contract as contract  # noqa: E402
from core.documentary_research_engine import fetch_source_page  # noqa: E402

DIMS = ("semantic", "audio", "captions", "assets", "facts")
SOURCE_RUN_ID = sys.argv[1]
SOURCE_SHA = sys.argv[2]


def main() -> int:
    evidence = Path("evidence")
    evidence.mkdir(exist_ok=True)
    packages = [Path(path) for path in contract.find_packages("artifact")]
    print("packages found:", len(packages), [str(path) for path in packages])
    package = packages[0]
    manifest = contract.read_manifest(package)
    print("mode:", manifest.get("mode"), "| job:", manifest.get("job_id"))
    print("qa statuses:", {name: contract.read_json(package / contract.QA_FILES[name], what=name).get("status")
                           for name in contract.QA_FILES if (package / contract.QA_FILES[name]).is_file()})
    records = [asset.get("rights", {}).get("captured_evidence")
               for scene in manifest.get("scenes") or [] for asset in scene.get("assets") or []]
    print("assets with a captured provider record:", sum(1 for record in records if record),
          "of", len(records))

    research = manifest.get("research") or {}
    print("research sources:", [(row.get("source_id"), str(row.get("url"))[:60])
                                for row in research.get("sources") or []])
    print("research claims:", [row.get("claim_id") for row in research.get("claims") or []])
    for scene in manifest.get("scenes") or []:
        print("scene", scene.get("scene_id"), "source_ids:", scene.get("source_ids"))

    receipt = reviewer.review_render(package, evidence / "rendered_review.json")
    print()
    print("## Review receipt")
    print(json.dumps({key: receipt.get(key) for key in
                      ("passed", "error", "review_models", "unverifiable_sources",
                       "unverifiable_rights_pages", "captured_rights_pages",
                       "source_tier_verification")}, indent=2)[:4000])

    sources = {}
    for row in (manifest.get("research") or {}).get("sources") or []:
        try:
            sources[str(row["source_id"])] = fetch_source_page(str(row["url"]))["text"]
        except Exception as exc:  # noqa: BLE001
            sources[str(row["source_id"])] = f"REFUSED: {str(exc)[:80]}"

    print()
    print("## Per-scene verdicts and quote checks")
    for clip in receipt.get("clips") or []:
        print(f"### clip at {clip.get('start')}s ({clip.get('duration')}s), model {clip.get('model')}")
        review = clip.get("review") or {}
        for scene_id, row in (review.get("scenes") or {}).items():
            verdicts = ", ".join(f"{dim}={str((row.get(dim) or {}).get('status'))}" for dim in DIMS)
            print(f"- {scene_id}: {verdicts}")
            for dim in DIMS:
                if str((row.get(dim) or {}).get("status")) != "PASS":
                    print(f"  {dim}: {str((row.get(dim) or {}).get('observation') or '')[:200]}")
            for source_id, quote in (row.get("quotes") or {}).items():
                text = sources.get(str(source_id))
                verdict = ("no source text" if text is None else
                           text if str(text).startswith("REFUSED:") else
                           "verbatim" if reviewer.valid_quote(sources, str(source_id), quote) else "NOT in page")
                print(f"  quote[{source_id}] {verdict}: {str(quote)[:60]!r}")

    print()
    print("## Release evaluation with this receipt")
    report = contract.evaluate_release(
        package, automated=True, expected_mode=str(manifest.get("mode")),
        expected_run_id=SOURCE_RUN_ID, expected_commit=SOURCE_SHA, rendered_review=receipt)
    print("allowed:", report.get("allowed"), "| outcome:", report.get("outcome"))
    print("automated_qa_passes:", report.get("automated_qa_passes"))
    for check in report.get("checks") or []:
        print(f"- {check.get('name')}: {check.get('status')} :: {str(check.get('detail'))[:500]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
