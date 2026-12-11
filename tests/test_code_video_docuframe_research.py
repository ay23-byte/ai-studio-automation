import pytest
from src import code_video_docuframe_research as research

def test_packet_requires_review(monkeypatch):
    leads=[{"publisher":f"Publisher {i}","title":"Wave physics","url":f"https://example.org/{i}"} for i in range(3)]
    monkeypatch.setattr(research,"documentary_reference_leads",lambda topic:leads)
    packet=research.collect("Wave physics",fetcher=lambda url:{"text":"Wave physics describes the propagation of disturbances through a medium and the transfer of energy without bulk transport of matter."})
    assert packet["status"]=="REVIEW_REQUIRED"
    assert len(packet["sources"])==3
    assert all(row["passages"] for row in packet["sources"])

def test_insufficient_sources(monkeypatch):
    monkeypatch.setattr(research,"documentary_reference_leads",lambda topic:[{"publisher":"One","title":"Wave physics","url":"https://example.org"}])
    with pytest.raises(ValueError,match="three distinct"):
        research.collect("Wave physics",fetcher=lambda url:{"text":"Wave physics describes the propagation of disturbances through a medium and the transfer of energy without bulk transport of matter."})

def test_unknown_topic(monkeypatch):
    monkeypatch.setattr(research,"documentary_reference_leads",lambda topic:[])
    with pytest.raises(ValueError,match="No curated"):
        research.collect("Unknown topic")
