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

def test_arbitrary_topic_with_manually_vetted_leads(monkeypatch):
    monkeypatch.setattr(research,"documentary_reference_leads",lambda topic:[])
    leads=[{"publisher":f"Publisher {i}","title":"Wave physics",
            "url":f"https://example.org/article-{i}"} for i in range(3)]
    result=research.collect("Wave physics",leads=leads,fetcher=lambda url:{
        "text":"Wave physics describes propagation of a disturbance, transferring energy through a medium without moving all the matter with it."})
    assert result["status"]=="REVIEW_REQUIRED"
    assert len(result["sources"])==3


def test_leads_reject_private_url_or_duplicate_publisher():
    leads=[{"publisher":f"Publisher {i}","title":"A verified article",
            "url":f"https://example.org/article-{i}"} for i in range(3)]
    leads[0]["url"]="http://127.0.0.1/test"
    with pytest.raises(ValueError):
        research.validate_leads(leads)
    leads[0]["url"]="https://example.org/article-0"
    leads[1]["publisher"]=leads[0]["publisher"]
    leads[2]["publisher"]=leads[0]["publisher"]
    with pytest.raises(ValueError,match="distinct publishers"):
        research.validate_leads(leads)
