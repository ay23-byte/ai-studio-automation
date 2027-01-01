"""§7.9 research acceptance: orchestration, review grounding and rejections.

The real-network path (Crossref/OpenAlex discovery and publisher fetches)
runs in the research-acceptance workflow; this suite drives the identical
orchestration with a synthetic packet so every local gate — review
grounding, provenance validation, script validation, traceability and all
rejection demonstrations — is exercised without the network.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import research_acceptance as ra


def synthetic_packet(topic: str = "Synthetic acceptance topic") -> dict:
    today = dt.date.today()
    publishers = ["Atlas Review", "Beacon Journal", "Cairn Press", "Delta Archive"]
    passages = [
        "The instrumentation study reports sustained observations across "
        "multiple observing seasons of the target system. "
        "Additional context follows the initial measurement record.",
        "Independent replication confirmed the measurement under laboratory "
        "conditions using calibrated equipment. "
        "The confirming run repeated the original protocol exactly.",
        "Archival records show the programme ran continuously since the "
        "facility opened to researchers worldwide. "
        "The archive holds dated logs for every published run.",
        "A later survey summarised the results for the wider community "
        "and listed the remaining open questions. "
        "The survey cites each primary measurement by identifier.",
    ]
    sources = []
    for i, (publisher, passage) in enumerate(zip(publishers, passages)):
        sources.append({
            "title": f"Retrieved record {i + 1}",
            "publisher": publisher,
            "url": f"https://example.org/record/{i + 1}",
            "passages": [passage],
            "published_at": f"2024-0{i + 1}-15",
            "retrieved_at": (today - dt.timedelta(days=1)).isoformat(),
            "license": "",
        })
    return {"topic": topic, "status": "REVIEW_REQUIRED", "sources": sources,
            "discovery_providers": ["crossref", "openalex"],
            "provider_errors": [],
            "limitations": ["Retrieved passages are not semantic fact verification"]}


@pytest.fixture()
def acceptance_run(monkeypatch, tmp_path):
    monkeypatch.setattr(ra, "collect",
                        lambda topic, **_kwargs: synthetic_packet(topic))
    code = ra.main(["--output", str(tmp_path), "--topic", "Synthetic topic"])
    report = json.loads(
        (tmp_path / "research_acceptance.json").read_text(encoding="utf-8"))
    return code, report


def test_full_acceptance_passes_with_grounded_research(acceptance_run):
    code, report = acceptance_run
    assert code == 0, report["failures"]
    assert report["passed"] is True
    topic = report["topics"][0]
    assert topic["status"] == "accepted"
    assert topic["sources"] >= 3 and topic["claims"] >= 3
    assert set(topic["publishers"]) >= {"Atlas Review", "Beacon Journal"}
    assert topic["traceability"]["fact_check_complete"] is False
    assert topic["traceability"]["coverage_review_required"] is True
    assert report["semantic_verification"]["human_review_required"] is True


def test_every_rejection_demo_rejects(acceptance_run):
    code, report = acceptance_run
    assert code == 0, report["failures"]
    names = [r["name"] for r in report["rejections"]]
    assert len(names) >= 8
    failed = [r for r in report["rejections"] if not r["rejected"]]
    assert not failed, failed


def test_provider_failure_fails_the_acceptance(monkeypatch, tmp_path):
    def broken(topic, **_kwargs):
        raise ValueError("Scholarly metadata retrieval failed")

    monkeypatch.setattr(ra, "collect", broken)
    code = ra.main(["--output", str(tmp_path), "--topic", "Synthetic topic"])
    report = json.loads(
        (tmp_path / "research_acceptance.json").read_text(encoding="utf-8"))
    assert code == 1
    assert report["passed"] is False
    assert any("Scholarly metadata retrieval failed" in f["error"]
               for f in report["failures"])


def test_review_requires_dated_passage_backed_claims():
    packet = synthetic_packet()
    for row in packet["sources"]:
        row.pop("published_at", None)
    with pytest.raises(ra.AcceptanceFailure):
        ra.build_review(packet, "Synthetic topic")


def test_review_quotes_are_verbatim_substrings():
    packet = synthetic_packet()
    review = ra.build_review(packet, "Synthetic topic")
    for claim in review["claims"]:
        row = packet["sources"][claim["source_index"]]
        assert claim["quote"] in row["passages"]
        assert claim["published_at"] == row["published_at"]


def test_traceability_mapping_reports_no_errors():
    packet = synthetic_packet()
    review = ra.build_review(packet, "Synthetic topic")
    from src.code_video_docuframe_dossier import convert
    dossier = convert(packet, review)
    from core.research_verification import build_research_verification_report
    trace = build_research_verification_report(
        ra.longform_view(dossier),
        discovery_sources=[{"url": row["url"]} for row in packet["sources"]])
    errors = [i for i in trace["issues"] if i.get("level") == "error"]
    assert not errors, errors
    assert trace["source_count"] == len(dossier.sources)
