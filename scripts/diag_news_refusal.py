"""Print exactly why the automatic news release refused a package. Temporary diagnostic.

    python scripts/diag_news_refusal.py <evidence-dir> <package-dir> <report.txt>

Reads the release run's own evidence (release_report.json, rendered_review.json) and the
build's package, then writes what each check decided and what the rendered review saw. No
model call: the receipt was produced by the release run itself.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def _json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _find(root: Path, name: str) -> Path | None:
    return next(iter(sorted(root.rglob(name))), None)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    evidence, package, out = Path(argv[0]), Path(argv[1]), Path(argv[2])
    lines: list[str] = []

    report = _json(evidence / "release_report.json") or _json(evidence / "automated_review.json") or {}
    lines.append(f"# News release refusal: evidence in {evidence}")
    lines.append("")
    lines.append(f"review_method: {report.get('review_method')}")
    lines.append(f"automated_qa_passes: {report.get('automated_qa_passes')}")
    lines.append(f"reviewer: {report.get('reviewer')}")
    lines.append("")
    lines.append("## Checks")
    for check in report.get("checks") or []:
        lines.append(f"- {check.get('status')} :: {check.get('name')} :: {check.get('detail')}")
    lines.append("")

    receipt = _json(evidence / "rendered_review.json") or {}
    lines.append("## Rendered review")
    lines.append(f"review_models: {receipt.get('review_models')}")
    lines.append(f"error: {receipt.get('error')}")
    lines.append(f"passed: {receipt.get('passed')}")
    lines.append(f"facts_sources: {receipt.get('facts_sources')}")
    lines.append(f"source_tier_verification: {receipt.get('source_tier_verification')}")
    lines.append(f"unverifiable_sources: {receipt.get('unverifiable_sources')}")
    captured = receipt.get("captured_rights_pages") or {}
    lines.append(f"captured_rights_pages: {len(captured)}")
    for clip in receipt.get("clips") or []:
        lines.append(f"clip at {clip.get('start')}s ({clip.get('duration')}s) model={clip.get('model')}")
        for scene in ((clip.get("review") or {}).get("scenes") or {}).items():
            name, body = scene
            dims = {k: (v or {}).get("status") for k, v in body.items() if isinstance(v, dict) and k != "quotes"}
            quotes = body.get("quotes") or {}
            lines.append(f"  {name}: {dims}")
            lines.append(f"    quotes: { {k: (str(v)[:90] + '…') for k, v in quotes.items()} }")
        for claim, body in ((clip.get("review") or {}).get("claims") or {}).items():
            lines.append(f"  claim {claim}: {body}")
    lines.append("")

    manifest_path = _find(package, "production_manifest.json")
    manifest = _json(manifest_path) if manifest_path else {}
    lines.append("## Package")
    lines.append(f"manifest: {manifest_path}")
    lines.append(f"mode: {manifest.get('mode')} scenes: {len(manifest.get('scenes') or [])}")
    research = manifest.get("research") or {}
    lines.append(f"sources: {[(row.get('source_id'), str(row.get('url'))[:70]) for row in research.get('sources') or []]}")
    lines.append(f"claims: {[row.get('claim_id') for row in research.get('claims') or []]}")
    for scene in manifest.get("scenes") or []:
        lines.append(f"scene {scene.get('scene_id')} source_ids: {scene.get('source_ids')} assets: {[a.get('asset_id') for a in scene.get('assets') or []]}")
    lines.append("")
    lines.append("## Package QA")
    for qa in sorted(package.rglob("qa/*.json")):
        data = _json(qa) or {}
        lines.append(f"- {qa.parent.parent.name}/{qa.name}: {data.get('status')} automated={data.get('automated_status')} check={data.get('automated_check')}")
        for detail in (data.get("details") or [])[:6]:
            lines.append(f"    {str(detail)[:300]}")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:40]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
