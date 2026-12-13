#!/usr/bin/env python3
"""Phase 4 research acceptance (mission §7.1/§7.2/§7.3/§7.6/§7.9).

For every topic this runs *real* Crossref/OpenAlex discovery, retrieves the
publisher pages, builds an editorial review whose quotes are verbatim
substrings of the retrieved passages, converts it into a provenance-complete
dossier, generates a script, and validates claim-ledger traceability.

It then demonstrates that fabricated, unsupported, contradictory, undated or
structurally invalid material is rejected. Semantic truth of a claim is never
certified here — human review remains required (§7.3) and the report says so.

Nothing is mocked: a provider outage, a blocked publisher page or a missing
rejection is a failed acceptance. Provider failures are isolated per topic
and recorded, never hidden.

Usage: python scripts/research_acceptance.py [--output DIR] [--topic TEXT]
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import re
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.research_verification import build_research_verification_report
from src.code_video_docuframe_dossier import convert, digest
from src.code_video_docuframe_research import collect
from src.production_v2.config import V2Config
from src.production_v2.research import validate_dossier
from src.production_v2.script_engine import build_script, validate_script

DEFAULT_TOPICS = [
    "James Webb Space Telescope exoplanet atmospheres",
    "India green revolution agricultural productivity",
]
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Editorial standing rule for the acceptance review only: a scholarly
# publisher of record reached through discovery is classified "reputable".
# Publication still requires independent editorial judgment.
ACCEPTANCE_TIER = "reputable"


def build_review(packet: dict, topic: str) -> dict:
    """Mechanical editorial review grounded verbatim in retrieved passages.

    Every claim is copied from a retrieved passage of a distinct publisher,
    every publication date comes from provider metadata (never invented),
    and quotes must remain substring-identical to the stored passages.
    """
    rows = packet.get("sources") or []
    today = dt.date.today().isoformat()
    claims = []
    seen_publishers = set()
    for index, row in enumerate(rows):
        publisher = str(row.get("publisher") or "").casefold()
        if not publisher or publisher in seen_publishers:
            continue
        published = str(row.get("published_at") or "")
        if not ISO_DATE.fullmatch(published) or published > today:
            continue
        passages = [p for p in row.get("passages") or []
                    if isinstance(p, str) and len(p.strip()) >= 75]
        if not passages:
            continue
        passage = passages[0]
        sentence = re.split(r"(?<=[.!?])\s", passage)[0].strip()
        if not 20 <= len(sentence) <= 600:
            sentence = passage[:300].strip()
        if not sentence or any(c["claim"] == sentence for c in claims):
            continue
        claims.append({
            "source_index": index,
            "quote": passage,
            "claim": sentence,
            "published_at": published,
            "reliability": ACCEPTANCE_TIER,
        })
        seen_publishers.add(publisher)
        if len(claims) >= 5:
            break
    if len(claims) < 3:
        raise AcceptanceFailure(
            f"topic {topic!r}: only {len(claims)} dated, passage-backed, "
            "distinct-publisher review claims available")
    return {
        "packet_sha256": digest(packet),
        "approved": True,
        "reviewer": "research-acceptance",
        "thesis": (f"Retrieved publisher evidence for {topic} supports the "
                   "reviewed claims below."),
        "claims": claims,
    }


def longform_view(dossier) -> dict:
    """Map the v2 dossier onto the long-form claim-ledger model."""
    return {
        "sources": [
            {"source_id": s.id, "title": s.title, "publisher": s.publisher,
             "published_at": s.published_at, "url": s.url,
             "supports": [s.evidence_passage] if s.evidence_passage else []}
            for s in dossier.sources],
        "claims": [
            {"claim_id": c.id, "text": c.text, "source_ids": c.source_ids,
             "evidence": c.evidence}
            for c in dossier.claims],
    }


def run_topic(topic: str) -> dict:
    """Real research -> review -> dossier -> script -> traceability."""
    packet = collect(topic, discover=True)
    review = build_review(packet, topic)
    dossier = convert(packet, review)
    assessment = validate_dossier(dossier, min_sources=3)
    if not assessment.accepted:
        raise AcceptanceFailure(
            f"topic {topic!r}: dossier rejected: " + "; ".join(assessment.issues[:5]))
    config = V2Config.from_env({})
    script = build_script(dossier, config)
    script_check = validate_script(script, dossier,
                                   config.rules_for(dossier.content_type))
    if not script_check.accepted:
        raise AcceptanceFailure(
            f"topic {topic!r}: script rejected: " + "; ".join(script_check.issues[:5]))
    trace = build_research_verification_report(
        longform_view(dossier),
        discovery_sources=[{"url": row["url"]} for row in packet["sources"]])
    trace_errors = [i for i in trace["issues"] if i.get("level") == "error"]
    if trace_errors:
        raise AcceptanceFailure(
            f"topic {topic!r}: traceability errors: "
            + "; ".join(i["message"] for i in trace_errors[:3]))
    return {
        "topic": topic,
        "status": "accepted",
        "discovery_providers": packet.get("discovery_providers", []),
        "provider_errors": packet.get("provider_errors", []),
        "packet_sha256": digest(packet),
        "publishers": sorted({s.publisher for s in dossier.sources}),
        "sources": len(dossier.sources),
        "claims": len(dossier.claims),
        "scenes": len(script.scenes),
        "limitations": packet.get("limitations", []),
        "traceability": {
            "source_count": trace["source_count"],
            "claim_count": trace["claim_count"],
            "fact_check_complete": trace["fact_check_complete"],
            "coverage_review_required": trace["coverage_review_required"],
            "notice": trace["notice"],
        },
        "_dossier": dossier,
        "_packet": packet,
        "_review": review,
        "_script": script,
        "_config": config,
    }


def rejection_demos(result: dict) -> list[dict]:
    """Every demo must end in rejection; a pass-through is an acceptance failure."""
    dossier = result["_dossier"]
    packet = result["_packet"]
    review = result["_review"]
    script = result["_script"]
    config = result["_config"]
    rules = config.rules_for(dossier.content_type)
    demos: list[tuple[str, object]] = []

    def future_source_date():
        data = copy.deepcopy(dossier)
        data.sources[0].published_at = f"{dt.date.today().year + 1}-01-01"
        return not validate_dossier(data, min_sources=3).accepted

    def unusable_source_url():
        data = copy.deepcopy(dossier)
        data.sources[0].url = "http://localhost:8080/internal"
        return not validate_dossier(data, min_sources=3).accepted

    def unsupported_claim():
        data = copy.deepcopy(dossier)
        data.claims[0].source_ids = []
        return not validate_dossier(data, min_sources=3).accepted

    def fabricated_number_absent_from_evidence():
        bad = copy.deepcopy(review)
        bad["claims"][0]["claim"] = (
            bad["claims"][0]["claim"] + " The revised total reached 999999 units.")
        try:
            convert(packet, bad)
        except ValueError:
            return True
        return False

    def missing_retrieval_provenance():
        data = copy.deepcopy(dossier)
        data.sources[0].retrieved_at = ""
        return not validate_dossier(data, min_sources=3).accepted

    def future_year_claim():
        data = copy.deepcopy(dossier)
        data.claims[0].text = "In 2099 the outcome will be finally confirmed."
        return not validate_dossier(data, min_sources=3).accepted

    def claim_postdating_its_source():
        data = copy.deepcopy(dossier)
        cited_id = data.claims[0].source_ids[0]
        cited = next(s for s in data.sources if s.id == cited_id)
        cited.published_at = "1999-01-01"
        data.claims[0].text = "A 2005 revision changed the recorded figure."
        return not validate_dossier(data, min_sources=3).accepted

    def failed_retrieval_status():
        data = copy.deepcopy(dossier)
        data.sources[0].retrieval_status = "failed"
        return not validate_dossier(data, min_sources=3).accepted

    def narration_exceeds_scene():
        bloated = copy.deepcopy(script)
        bloated.scenes[1].narration = " ".join(["word"] * 60)
        return not validate_script(bloated, dossier, rules).accepted

    def devanagari_narration_in_english_script():
        localized = copy.deepcopy(script)
        localized.scenes[1].narration = "यह एक अस्वीकृत नैरेटिव परीक्षण है"
        return not validate_script(localized, dossier, rules).accepted

    demos = [
        ("fabricated_future_source_date", future_source_date),
        ("unusable_source_url", unusable_source_url),
        ("unsupported_claim_without_sources", unsupported_claim),
        ("claim_number_absent_from_evidence", fabricated_number_absent_from_evidence),
        ("missing_retrieval_provenance", missing_retrieval_provenance),
        ("future_year_claim", future_year_claim),
        ("claim_postdating_its_source", claim_postdating_its_source),
        ("failed_retrieval_status", failed_retrieval_status),
        ("narration_exceeds_scene_duration", narration_exceeds_scene),
        ("devanagari_narration_in_english_script", devanagari_narration_in_english_script),
    ]
    outcomes = []
    for name, fn in demos:
        try:
            rejected = bool(fn())
            reason = "" if rejected else "material was NOT rejected"
        except Exception as exc:  # a crash inside a demo is also a failure
            rejected = False
            reason = f"demo crashed: {type(exc).__name__}: {exc}"
        outcomes.append({"name": name, "rejected": rejected,
                         "reason": reason[:300]})
    return outcomes


class AcceptanceFailure(RuntimeError):
    pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=Path("build/research_acceptance"))
    parser.add_argument("--topic", action="append", dest="topics",
                        help="Override the default acceptance topics (repeatable)")
    args = parser.parse_args(argv)
    topics = args.topics or list(DEFAULT_TOPICS)

    report: dict = {
        "schema_version": 1,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "topics": [],
        "rejections": [],
        "failures": [],
        "semantic_verification": {
            "human_review_required": True,
            "note": ("Keyword, numeric-token or structural matches never certify "
                     "a claim; an editor must open each source and record an "
                     "evidence-based decision (§7.3)."),
        },
    }
    accepted_results = []
    for topic in topics:
        try:
            result = run_topic(topic)
            accepted_results.append(result)
            entry = {k: v for k, v in result.items() if not k.startswith("_")}
            report["topics"].append(entry)
        except Exception as exc:
            report["failures"].append(
                {"topic": topic, "error": f"{type(exc).__name__}: {exc}"[:500],
                 "trace": traceback.format_exc()[-2000:]})
            report["topics"].append({"topic": topic, "status": "failed",
                                     "error": f"{type(exc).__name__}: {exc}"[:500]})

    if accepted_results:
        try:
            report["rejections"] = rejection_demos(accepted_results[0])
        except Exception as exc:
            report["failures"].append(
                {"topic": "rejection-demos",
                 "error": f"{type(exc).__name__}: {exc}"[:500],
                 "trace": traceback.format_exc()[-2000:]})
    else:
        report["failures"].append(
            {"topic": "rejection-demos",
             "error": "no accepted dossier available to exercise rejections"})

    not_rejected = [r["name"] for r in report["rejections"]
                    if not r.get("rejected")]
    if not_rejected:
        report["failures"].append(
            {"topic": "rejection-demos",
             "error": "material was not rejected: " + ", ".join(not_rejected)})
    if len(accepted_results) < len(topics):
        report["failures"].append(
            {"topic": "coverage",
             "error": f"only {len(accepted_results)}/{len(topics)} topics "
                      "produced accepted dossiers and scripts"})
    if len(accepted_results) < 2 and not args.topics:
        report["failures"].append(
            {"topic": "coverage",
             "error": "fewer than two unrelated topics accepted (§7.9)"})

    report["passed"] = not report["failures"]
    args.output.mkdir(parents=True, exist_ok=True)
    out = args.output / "research_acceptance.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(json.dumps({
        "passed": report["passed"],
        "topics_accepted": len(accepted_results),
        "topics_total": len(topics),
        "rejections_verified": sum(1 for r in report["rejections"]
                                   if r.get("rejected")),
        "rejections_total": len(report["rejections"]),
        "failures": [f["error"] for f in report["failures"]],
        "report": str(out),
    }, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
