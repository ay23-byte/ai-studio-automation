from unittest.mock import Mock, patch

import requests

from core import documentary_discovery as discovery
from core.documentary_claim_ledger import collect_documentary_leads


def lead(domain, suffix="a"):
    return {"url": f"https://{domain}/{suffix}", "title": "Relevant study", "publisher": domain}


def response(payload):
    value = Mock(status_code=200)
    value.json.return_value = payload
    return value


def test_crossref_prefers_publisher_page_over_doi_and_skips_corrections():
    data = {"message": {"items": [
        {"title": ["A paper"], "publisher": "Journal", "URL": "https://doi.org/10.1/a",
         "resource": {"primary": {"URL": "https://journal.example/paper"}}},
        {"title": ["Correction"], "publisher": "Journal", "URL": "https://doi.org/10.1/b",
         "update-to": [{"DOI": "10.1/a"}]},
    ]}}
    with patch.object(discovery.requests, "get", return_value=response(data)) as get:
        assert discovery._crossref("iron crystal") == [
            {"title": "A paper", "publisher": "Journal", "url": "https://journal.example/paper"}]
        assert get.call_args.kwargs["timeout"] == (4, 8)


def test_datacite_rejects_non_https_or_credential_urls():
    def record(url):
        return {"attributes": {"titles": [{"title": "Dataset"}], "url": url,
                               "publisher": {"name": "University"}}}
    data = {"data": [record("https://data.example/item"),
                     record("http://data.example/item"), record("https://user@data.example/item")]}
    with patch.object(discovery.requests, "get", return_value=response(data)):
        rows = discovery._datacite("solid state")
    assert [row for row in rows if row] == [
        {"url": "https://data.example/item", "title": "Dataset", "publisher": "University"}]


def test_arxiv_atom_preprint_is_not_peer_review_label():
    atom = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
    <id>http://arxiv.org/abs/1234.5678v1</id><title>Test preprint</title>
    </entry></feed>'''
    with patch.object(discovery.requests, "get", return_value=Mock(status_code=200, content=atom)):
        assert discovery._arxiv("test preprint") == [{"url": "https://arxiv.org/abs/1234.5678v1",
                                                     "title": "Test preprint", "publisher": "arXiv (preprint)"}]


def test_openalex_optional_and_retracted_results_ignored(monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    with patch.object(discovery.requests, "get") as get:
        assert discovery._openalex("topic") == []
        get.assert_not_called()
    monkeypatch.setenv("OPENALEX_API_KEY", "test-only")
    item = {"title": "Paper", "is_retracted": False, "primary_location": {
        "landing_page_url": "https://journal.example/paper", "source": {"display_name": "Journal"}}}
    with patch.object(discovery.requests, "get", return_value=response({"results": [item, {**item, "is_retracted": True}]})):
        assert len(discovery._openalex("topic")) == 1


def test_provider_outage_does_not_discard_other_results(monkeypatch):
    monkeypatch.setenv("DOCUMENTARY_INDEPENDENT_DISCOVERY", "1")
    a, b = lead("alpha.org"), lead("beta.org")
    with (patch.object(discovery, "_crossref", side_effect=requests.Timeout),
          patch.object(discovery, "_datacite", return_value=[a, b]),
          patch.object(discovery, "_arxiv", return_value=[a]),
          patch.object(discovery, "_openalex", return_value=[])):
        assert discovery.independent_documentary_leads("Topic") == [a, b]


def test_many_leads_on_one_host_trigger_independent_discovery_and_diversity():
    first = [lead("sub.example.org", str(i)) for i in range(15)]
    independent = [lead(f"publisher{i}.org") for i in range(4)]
    ask = Mock(return_value={"sources": []})
    discover = Mock(return_value=independent)
    result = collect_documentary_leads("topic", first, [], 8, ask, discover=discover, min_domains=5)
    assert len(result) == 12
    assert result[:5] == [first[0], *independent]
    discover.assert_called_once_with("topic")
    ask.assert_not_called()


def test_replacement_excludes_sibling_subdomains_and_previously_tried_url():
    excluded = lead("sub.example.org")
    usable = lead("publisher.org")
    discover = Mock(return_value=[lead("another.example.org"), excluded, usable])
    result = collect_documentary_leads("topic", [], [], 8, Mock(return_value={"sources": []}),
        exclude=[excluded["url"]], exclude_domains=["example.org"], discover=discover, min_domains=5)
    assert result == [usable]
