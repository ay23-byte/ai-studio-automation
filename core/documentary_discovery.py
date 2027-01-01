"""Independent, bounded scholarly discovery for documentary research.

The API records are leads, not evidence. Only the existing public-page fetch
and claim audit may admit them to a documentary. No model-generated URLs,
paid searches or embedded abstracts are trusted here.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

import requests

_TIMEOUT = (4, 8)
_LIMIT = 12
_HEADERS = {"User-Agent": "AIStudioDocumentary/1.0 (research discovery)"}


def _json(url, params):
    response = requests.get(url, params=params, headers=_HEADERS, timeout=_TIMEOUT,
                            allow_redirects=False)
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError("non-success discovery response")
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("invalid discovery response")
    return payload


def _text(value):
    return " ".join(value.split())[:500] if isinstance(value, str) else ""


def _lead(url, title, publisher):
    url, title, publisher = _text(url), _text(title), _text(publisher)
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.port not in (443, None)):
            return None
    except ValueError:
        return None
    if title and publisher:
        return {"url": url, "title": title, "publisher": publisher}
    return None


def _crossref(topic):
    data = _json("https://api.crossref.org/works", {
        "query.bibliographic": topic, "rows": _LIMIT,
        "select": "title,publisher,URL,resource,update-to,type",
    })
    rows = []
    for item in data.get("message", {}).get("items", [])[:_LIMIT]:
        if not isinstance(item, dict):
            continue
        # Do not preselect corrections/retractions as factual evidence.
        if item.get("update-to") or item.get("type") == "component":
            continue
        titles = item.get("title") or []
        if not isinstance(titles, list) or not titles:
            continue
        primary = (item.get("resource") or {}).get("primary") or {}
        rows.append(_lead(primary.get("URL") or item.get("URL"), titles[0], item.get("publisher")))
    return rows


def _datacite(topic):
    # DataCite's query language accepts field-qualified search; restrict input
    # to words instead of letting a topic alter the query grammar.
    query = " ".join(re.findall(r"[^\W_]+", topic, re.UNICODE))
    if not query:
        return []
    data = _json("https://api.datacite.org/dois", {"query": query, "page[size]": _LIMIT})
    rows = []
    for item in data.get("data", [])[:_LIMIT]:
        record = item.get("attributes", {}) if isinstance(item, dict) else {}
        titles = record.get("titles") or []
        title = titles[0].get("title") if titles and isinstance(titles[0], dict) else ""
        publisher = record.get("publisher")
        if isinstance(publisher, dict):
            publisher = publisher.get("name")
        rows.append(_lead(record.get("url"), title, publisher))
    return rows


def _openalex(topic):
    key = os.getenv("OPENALEX_API_KEY", "").strip()
    if not key:
        return []
    data = _json("https://api.openalex.org/works", {
        "api_key": key, "search": topic, "per_page": _LIMIT,
        "filter": "is_retracted:false", "select": "title,primary_location,best_oa_location,is_retracted",
    })
    rows = []
    for item in data.get("results", [])[:_LIMIT]:
        if not isinstance(item, dict) or item.get("is_retracted") is not False:
            continue
        location = item.get("best_oa_location") or item.get("primary_location") or {}
        source = location.get("source") or {}
        rows.append(_lead(location.get("landing_page_url"), item.get("title"),
                          source.get("display_name") or source.get("host_organization_name")))
    return rows


def _arxiv(topic):
    # One bounded Atom request; preserve the preprint label (not peer review).
    words = re.findall(r"[^\W_]+", topic, re.UNICODE)
    stop = {"the", "a", "an", "how", "what", "why", "is", "are", "of", "and", "in", "to", "for"}
    terms = [word for word in words if word.casefold() not in stop][:6]
    if not terms:
        return []
    response = requests.get("https://export.arxiv.org/api/query", params={
        "search_query": " AND ".join(f'all:"{term}"' for term in terms), "start": 0, "max_results": _LIMIT,
    }, headers=_HEADERS, timeout=_TIMEOUT, allow_redirects=False)
    response.raise_for_status()
    if response.status_code != 200 or len(response.content) > 2_000_000:
        raise ValueError("invalid arXiv response")
    # Reject DTD/entity declarations even if the standard parser is hardened.
    if b"<!DOCTYPE" in response.content.upper() or b"<!ENTITY" in response.content.upper():
        raise ValueError("unexpected XML declarations")
    root = ET.fromstring(response.content)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    rows = []
    for item in root.findall("a:entry", ns)[:_LIMIT]:
        title = item.findtext("a:title", default="", namespaces=ns)
        url = item.findtext("a:id", default="", namespaces=ns)
        if url.startswith("http://arxiv.org/abs/"):
            url = "https://" + url[len("http://"):]
        if url.startswith("https://arxiv.org/abs/"):
            rows.append(_lead(url, title, "arXiv (preprint)"))
    return rows


def independent_documentary_leads(topic):
    """Search at most once per provider, isolate outages, interleave successes."""
    topic = _text(topic)[:240]
    if not topic or os.getenv("DOCUMENTARY_INDEPENDENT_DISCOVERY", "1") == "0":
        return []
    providers = (("crossref", _crossref), ("datacite", _datacite),
                 ("arxiv", _arxiv), ("openalex", _openalex))

    def run(pair):
        name, provider = pair
        try:
            return [lead for lead in provider(topic) if lead]
        except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError, IndexError, ET.ParseError):
            # Never log exception strings: URLs may contain API credentials.
            print(f"Documentary discovery {name} unavailable.")
            return []

    with ThreadPoolExecutor(max_workers=len(providers)) as pool:
        batches = list(pool.map(run, providers))
    leads = {}
    for index in range(_LIMIT):
        for batch in batches:
            if index < len(batch):
                lead = batch[index]
                leads.setdefault(lead["url"], lead)
    return list(leads.values())
