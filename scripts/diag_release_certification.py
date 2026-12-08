#!/usr/bin/env python3
"""TEMPORARY diagnostic: does the real rendered review certify a real daily-news package?

Automatic release has never certified a daily Short. Two things decide whether it can:
the model's per-dimension verdicts on the actual clip, and whether the quotes it returns
are verbatim passages the review can verify. This runs the real review (real Gemini call)
on a downloaded build artifact and prints only verdicts, truncated observations and
quote-match results — it does not publish the publisher text it checks against.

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


def main() -> int:
    evidence = Path("evidence")
    evidence.mkdir(exist_ok=True)
    packages = [Path(path) for path in contract.find_packages("artifact")]
    print("packages found:", len(packages), [str(path) for path in packages])
    package = packages[0]
    manifest = contract.read_manifest(package)

    receipt = reviewer.review_render(package, evidence / "rendered_review.json")
    print()
    print("## Review receipt")
    print(json.dumps({key: receipt.get(key) for key in
                      ("passed", "error", "review_models", "unverifiable_sources",
                       "unverifiable_rights_pages", "captured_rights_pages",
                       "source_tier_verification")}, indent=2)[:4000])

    # The publisher texts the review checks quotes against.
    sources = {}
    for row in (manifest.get("research") or {}).get("sources") or []:
        try:
            sources[str(row["source_id"])] = fetch_source_page(str(row["url"]))["text"]
        except Exception as exc:  # noqa: BLE001
            sources[str(row["source_id"])] = f"REFUSED: {str(exc)[:80]}"

    print()
    print("## Per-scene verdicts and quote checks")
    for clip in receipt.get("clips") or []:
        print(f"### clip at {clip.get('start')}s ({clip.get('duration')}s)")
        review = clip.get("review") or {}
        for scene_id, row in (review.get("scenes") or {}).items():
            verdicts = ", ".join(
                f"{dim}={str((row.get(dim) or {}).get('status'))}" for dim in DIMS)
            observation = str((row.get("facts") or {}).get("observation") or "")[:180]
            print(f"- {scene_id}: {verdicts}")
            print(f"  facts observation: {observation}")
            for source_id, quote in (row.get("quotes") or {}).items():
                text = sources.get(str(source_id))
                if text is None:
                    verdict = "no source text"
                elif text.startswith("REFUSED:"):
                    verdict = text
                else:
                    verdict = "verbatim" if reviewer.valid_quote(sources, str(source_id), quote) else "NOT in page"
                print(f"  quote[{source_id}] {verdict}: {str(quote)[:60]!r}")
        claims = review.get("claims") or {}
        if claims:
            print(f"- claims returned: {sorted(claims)}")

    print()
    print("## Release evaluation with this receipt")
    report = contract.evaluate_release(package, automated=True, rendered_review=receipt)
    print("allowed:", report.get("allowed"), "| outcome:", report.get("outcome"))
    print("automated_qa_passes:", report.get("automated_qa_passes"))
    for check in report.get("checks") or []:
        print(f"- {check.get('name')}: {check.get('status')} :: {str(check.get('detail'))[:400]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
