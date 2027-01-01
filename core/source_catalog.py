"""Optional public catalogues. Returned URLs are leads, never verified evidence."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import html
import json
import os
import re
import sys
import threading
import time
from urllib.parse import quote, urlsplit
import xml.etree.ElementTree as ET

import requests

AGENT = "AI-Studio-Automation/1.0 (+https://github.com/ay23-byte/ai-studio-automation)"
CATALOGS = ("crossref", "openalex", "arxiv", "esa", "noaa", "usgs", "smithsonian")
_arxiv_lock = threading.Lock()
_last_query = 0.0


def fetch(url, params=None, limit=2_000_000):
    """Only called with adapter-owned endpoints, never a script-supplied URL."""
    with requests.get(url, params=params, stream=True, timeout=(8, 25), allow_redirects=False,
                      headers={"User-Agent": AGENT}) as response:
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        data = bytearray()
        started = time.monotonic()
        for chunk in response.iter_content(65536):
            if len(data)+len(chunk) > limit or time.monotonic()-started > 35:
                raise ValueError("Response exceeds budget")
            data.extend(chunk)
    if not data:
        raise ValueError("Empty response")
    return bytes(data)


def _xml(data):
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper() or b'\x00' in data:
        raise ValueError("Unsupported XML")
    return ET.fromstring(data)


def _rows(name, topic):
    if name == "arxiv":
        global _last_query
        with _arxiv_lock:
            time.sleep(max(0, 3.1 - (time.monotonic()-_last_query)))
            try:
                data = fetch("https://export.arxiv.org/api/query",
                             {"search_query": "all:" + topic, "max_results": 3})
            finally:
                _last_query = time.monotonic()
        for item in _xml(data).findall("{*}entry"):
            link = item.findtext("{*}id", "")
            if re.fullmatch(r"https?://arxiv.org/abs/[\w./-]+", link):
                yield "arXiv (preprint)", item.findtext("{*}title"), link.replace("http:", "https:")
    elif name == "crossref":
        obj = json.loads(fetch("https://api.crossref.org/works", {"query.title": topic, "rows": 3}))
        for item in obj["message"]["items"]:
            if item.get("title") and item.get("DOI"):
                yield item.get("publisher") or "Crossref", item["title"][0], _doi(item["DOI"])
    elif name == "openalex":
        obj = json.loads(fetch("https://api.openalex.org/works", {"search": topic, "per_page": 3}))
        for item in obj["results"]:
            if not item.get("is_retracted") and item.get("doi"):
                loc = item.get("primary_location") or {}
                yield (loc.get("source") or {}).get("display_name") or "OpenAlex", item["title"], _doi(item["doi"])
    elif name == "esa":
        rss = _xml(fetch("https://www.esa.int/rss/science.rss"))
        for row in rss.findall(".//item"):
            yield "ESA", row.findtext("title"), row.findtext("link")
    elif name == "noaa":
        rows = json.loads(fetch("https://oceanexplorer.noaa.gov/wp-json/wp/v2/search",
                                {"search": topic, "per_page": 3}))
        for row in rows:
            yield "NOAA Ocean Exploration", row["title"], row["url"]
    elif name == "smithsonian":
        params = {"q": topic, "rows": 3, "api_key": os.getenv("SMITHSONIAN_API_KEY") or "DEMO_KEY"}
        obj = json.loads(fetch("https://api.si.edu/openaccess/api/v1.0/search", params))
        for row in obj["response"]["rows"]:
            info = row["content"]["descriptiveNonRepeating"]
            yield "Smithsonian", row["title"], info.get("record_link")
    elif name == "usgs":
        if re.search(r"\b(earthquakes?|quakes?)\b", topic, re.I):
            feed = json.loads(fetch("https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_month.geojson"))
            for feature in feed["features"]:
                props = feature["properties"]
                yield "USGS", "Earthquake " + props["title"], props["url"]
            return
        obj = json.loads(fetch("https://www.sciencebase.gov/catalog/items",
                               {"q": topic, "format": "json", "max": 5, "fields": "id,title,provenance"}))
        for item in obj["items"]:
            if re.fullmatch("[0-9a-f]{24}", item["id"]):
                yield "ScienceBase (USGS)", item["title"], "https://www.sciencebase.gov/catalog/item/" + item["id"]


def _doi(value):
    identifier = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value.strip().lower())
    if re.fullmatch(r"10\.\d{4,9}/\S+", identifier):
        return "https://doi.org/" + quote(identifier, safe="/")


def search(name, topic):
    if name not in CATALOGS:
        raise ValueError("Unknown research catalogue")
    topic = " ".join(topic.split())[:180]
    if not topic:
        raise ValueError("A subject is required")
    terms = set(re.findall(r"\w{3,}", topic.casefold())) - {"and", "how", "why", "the", "for", "what", "does"}
    results = []
    hosts = {"smithsonian": "si.edu", "esa": "esa.int", "noaa": "noaa.gov",
             "arxiv": "arxiv.org", "usgs": "sciencebase.gov"}
    allowed = hosts.get(name, "doi.org")
    if name == "usgs" and re.search(r"\b(earthquakes?|quakes?)\b", topic, re.I):
        allowed = "earthquake.usgs.gov"
        terms.add("earthquake")
    for publisher, title, url in _rows(name, topic):
        if not title or not url:
            continue
        title = " ".join(html.unescape(re.sub("<[^>]*>", "", title)).split())[:300]
        link = urlsplit(url)
        if (link.scheme != "https" or link.username or link.password or link.port not in (None,443)
                or not link.hostname or not (link.hostname == allowed or link.hostname.endswith("."+allowed))):
            continue
        if not terms.intersection(re.findall(r"\w+", title.casefold())):
            continue
        results.append(dict(title=title, publisher=publisher, url=url, catalog=name))
    return results[:3]


def discover(topic, names):
    requested = list(dict.fromkeys(n.strip().lower() for n in names if n.strip()))
    if not requested:
        return []
    if set(requested)-set(CATALOGS):
        raise ValueError("Unknown research catalogue")
    def lookup(name):
        try:
            return search(name, topic)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, ET.ParseError,
                requests.RequestException, RecursionError, OSError) as exc:
            # Provider exceptions may contain query credentials.
            print(f"Research catalogue {name} unavailable ({type(exc).__name__})", file=sys.stderr)
            return []
    leads = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        batches = list(pool.map(lookup, requested))
    for rank in range(3):
        for batch in batches:
            if rank < len(batch):
                row = batch[rank]
                leads.setdefault(row["url"], row)
    return list(leads.values())[:12]
