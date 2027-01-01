"""Regression coverage for repairing a near-pass without rebuilding its ledger."""
from core.documentary_research_engine import audit_documentary_sources
from core.documentary_source_repair import repair_rejected_claims


def test_narrowing_repairs_only_the_failed_claim_and_its_narration():
    accepted = "The Toyota archive records when the labor dispute ended."
    rejected = "In 1946, Kiichiro Toyoda personally restored factories and organized Toyota's dealer network."
    narrowed = "Kiichiro Toyoda invited representatives to rebuild Toyota's dealer network."
    source_text = accepted + " " + narrowed + (
        " The company's timeline also discusses domestic automotive production and corporate history."
    )
    source = {"source_id": "S1", "url": "https://example.org/toyota"}
    script = {
        "sources": [source],
        "claims": [
            {"claim_id": "C1", "text": accepted, "source_ids": ["S1"], "evidence": accepted},
            {"claim_id": "C2", "text": rejected, "source_ids": ["S1"], "evidence": rejected},
        ],
        "sections": [
            {"claim_refs": ["C1", "C2"], "narration": accepted + " " + rejected},
            {"claim_refs": ["C1"], "narration": accepted},
        ],
    }

    def fetch(_url):
        return {"text": source_text}

    report = audit_documentary_sources(script, fetcher=fetch)
    assert report["source_text_supported_claim_count"] == 1

    patch = {
        "claims": [{"claim_id": "C2", "text": narrowed}],
        "edits": [{"claim_id": "C2", "section_index": 0, "before": rejected, "after": narrowed}],
    }
    result = repair_rejected_claims(script, report, lambda _prompt: patch)
    assert result["claims"][0] == script["claims"][0]
    assert result["sections"][1] == script["sections"][1]
    assert result["sources"] == script["sources"]
    assert result["sections"][0]["narration"] == accepted + " " + narrowed
    assert script["sections"][0]["narration"] == accepted + " " + rejected
    assert audit_documentary_sources(result, fetcher=fetch)["status"] == "PASS"

    bad = {**patch, "edits": [{**patch["edits"][0], "before": accepted}]}
    assert repair_rejected_claims(script, report, lambda _: bad) is None
    bad = {**patch, "claims": patch["claims"] + [{"claim_id": "C1", "text": "Changed"}]}
    assert repair_rejected_claims(script, report, lambda _: bad) is None
    script["sections"][1]["claim_refs"].append("C2")
    assert repair_rejected_claims(script, report, lambda _: patch) is None
