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


def _scholarly_metadata(url):
    if "crossref" in url:
        return {"message":{"items":[
            {"DOI":f"10.1234/wave-{i}", "publisher":f"Research Press {i}",
             "title":["Wave propagation and energy transfer"]}
            for i in range(3)]}}
    return {"results":[
        {"doi":f"https://doi.org/10.5678/wave-{i}",
         "title":"Wave propagation and scientific evidence",
         "primary_location":{"source":{"display_name":f"Journal {i}"}}}
        for i in range(3)]}


def test_crossref_openalex_discovery_combines_independent_metadata():
    result=research.discover_leads("Wave physics & energy",
                                   request_json=_scholarly_metadata)
    assert result["providers"]==["crossref","openalex"]
    assert len(result["leads"])==6
    assert len({s["publisher"] for s in result["leads"]})==6
    assert all(s["url"].startswith("https://doi.org/10.") for s in result["leads"])
    assert not result["provider_errors"]


def test_discovered_sources_are_only_review_candidates():
    topic="Wave physics and energy"
    packet=research.collect(
        topic,discover=True,discovery_fetcher=_scholarly_metadata,
        fetcher=lambda _:{"text":"Wave physics describes the propagation of disturbances and the transfer of energy. "
                                  "The subject of wave physics is explained by this independently reviewed source."})
    assert packet["status"]=="REVIEW_REQUIRED"
    assert len(packet["sources"])>=3
    assert "crossref" in packet["discovery_providers"]
    assert any("not semantic fact verification" in note for note in packet["limitations"])


def test_rejects_malformed_doi_and_private_landing_page():
    assert not research._doi_url("javascript:alert(1)")
    assert research._doi_url("10.1234/article-name")=="https://doi.org/10.1234/article-name"
    payload={"results":[
        {"title":"Wave","doi":None,
         "primary_location":{"landing_page_url":"http://127.0.0.1/data",
                             "source":{"display_name":"Local source"}}},
        {"title":"Wave","doi":"https://doi.org/10.1234/review",
         "primary_location":{"source":{"display_name":"Public journal"}}}]}
    rows=list(research._openalex_rows(payload))
    assert len(rows)==1
    assert rows[0]["url"].startswith("https://doi.org/")


def test_rejects_insufficient_diversity_after_discovery():
    def one_publisher(_):
        return {"message":{"items":[
            {"DOI":f"10.3333/x{i}", "publisher":"One publisher","title":["Wave physics"]}
            for i in range(4)]}}
    with pytest.raises(ValueError,match="fewer than three"):
        research.discover_leads("Wave physics",providers=("crossref",),
                               request_json=one_publisher)


def test_provider_error_visible_when_second_provider_succeeds():
    def one_provider(url):
        if "crossref" in url:
            raise ValueError("Provider unavailable")
        return {"results":[
            {"doi":f"https://doi.org/10.5678/x-{i}",
             "title":"Wave physics source",
             "primary_location":{"source":{"display_name":f"Outlet {i}"}}}
            for i in range(3)]}
    result=research.discover_leads("Wave physics",request_json=one_provider)
    assert result["provider_errors"]==["crossref: ValueError"]
    assert result["providers"]==["openalex"]


def test_discovery_is_opt_in_and_never_combined_with_supplied_leads():
    with pytest.raises(ValueError,match="mutually exclusive"):
        research.collect("Wave physics",discover=True,leads=[])
    with pytest.raises(ValueError,match="Unknown research provider"):
        research.discover_leads("Wave physics",providers=("arbitrary-url",))


def test_reject_unrecognized_discovery_endpoint():
    with pytest.raises(ValueError,match="Unsupported scholarly"):
        research._api_json("https://localhost/secrets")
