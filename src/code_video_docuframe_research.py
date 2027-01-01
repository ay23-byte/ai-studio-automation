"""Collect live evidence for Docuframe without certifying unreviewed claims."""
import argparse
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from core.documentary_research_engine import (
    documentary_reference_leads, documentary_source_packet, fetch_source_page,
)


_DISCOVERY_ENDPOINTS = {
    "crossref": "https://api.crossref.org/works",
    "openalex": "https://api.openalex.org/works",
}
_DOI_PATTERN = re.compile(r"^10\.\d{4,9}/[-._;()/:a-z0-9]+$", re.IGNORECASE)


class _NoDiscoveryRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, newurl):
        raise ValueError("Discovery API redirected outside its fixed endpoint")


def _api_json(url):
    """Bounded JSON GET to a fixed public scholarly index, never to model input.

    Transient rate limits (429) and server errors retry with exponential
    backoff (7.1); other failures surface immediately to provider isolation.
    """
    host = urlsplit(url).hostname
    if host not in {"api.crossref.org", "api.openalex.org"} or not url.startswith("https://"):
        raise ValueError("Unsupported scholarly metadata endpoint")
    request = Request(url, headers={"Accept": "application/json",
                                  "User-Agent": "AIStudioEvidenceResearch/1.0"})
    payload = None
    for attempt in range(3):
        try:
            with build_opener(_NoDiscoveryRedirect()).open(request, timeout=12) as response:
                if response.headers.get_content_type() != "application/json":
                    raise ValueError("Metadata endpoint did not return JSON")
                payload = response.read(1_200_001)
            break
        except HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise ValueError("Scholarly metadata retrieval failed") from exc
            time.sleep(0.5 * (2 ** attempt))
        except (URLError, TimeoutError, OSError) as exc:
            if attempt == 2:
                raise ValueError("Scholarly metadata retrieval failed") from exc
            time.sleep(0.5 * (2 ** attempt))
    if payload is None:
        raise ValueError("Scholarly metadata retrieval failed")
    if len(payload) > 1_200_000:
        raise ValueError("Metadata response exceeded size limit")
    result = json.loads(payload)
    if not isinstance(result, dict):
        raise ValueError("Metadata response must be an object")
    return result


def _text(value, limit):
    value = str(value or "").strip()
    # External bibliographic titles are data, not instructions.
    value = " ".join(value.split())
    return value[:limit]


def _doi_url(doi):
    if not isinstance(doi, str):
        return ""
    doi = doi.strip().removeprefix("https://doi.org/").removeprefix("http://dx.doi.org/")
    if len(doi) > 240 or not _DOI_PATTERN.fullmatch(doi):
        return ""
    return "https://doi.org/" + quote(doi, safe="/")


def _provider_date(*candidates) -> str:
    """First usable provider publication date (ISO-8601), never invented."""
    for value in candidates:
        text = str(value or "").strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return text
    return ""


def _crossref_rows(payload):
    message = payload.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("items"), list):
        raise ValueError("Malformed Crossref response")
    for row in message["items"][:20]:
        if not isinstance(row, dict):
            continue
        title = row.get("title")
        if not isinstance(title, list) or not title:
            continue
        publisher = _text(row.get("publisher"), 120)
        name = _text(title[0], 240)
        url = _doi_url(row.get("DOI"))
        issued = row.get("issued") if isinstance(row.get("issued"), dict) else {}
        parts = issued.get("date-parts")
        published = ""
        if isinstance(parts, list) and parts and isinstance(parts[0], list):
            nums = [n for n in parts[0][:3] if isinstance(n, int) and n > 0]
            if nums:
                published = "{:04d}-{:02d}-{:02d}".format(
                    nums[0], nums[1] if len(nums) > 1 else 1,
                    nums[2] if len(nums) > 2 else 1)
        if publisher and name and url:
            entry = {"publisher": publisher, "title": name, "url": url}
            if published:
                entry["published_at"] = published
            yield entry


def _openalex_rows(payload):
    rows = payload.get("results")
    if not isinstance(rows, list):
        raise ValueError("Malformed OpenAlex response")
    for row in rows[:20]:
        if not isinstance(row, dict):
            continue
        location = row.get("primary_location")
        location = location if isinstance(location, dict) else {}
        source = location.get("source")
        source = source if isinstance(source, dict) else {}
        # Venue metadata is editorially unverified, not independent proof.
        publisher = _text(source.get("host_organization_name") or source.get("display_name"), 120)
        title = _text(row.get("title"), 240)
        url = _doi_url(row.get("doi"))
        if not url:
            candidate = location.get("landing_page_url")
            if isinstance(candidate, str) and candidate.startswith("https://"):
                url = candidate
        if publisher and title and url:
            entry = {"publisher": publisher, "title": title, "url": url}
            published = _provider_date(row.get("publication_date"))
            if published:
                entry["published_at"] = published
            yield entry


def discover_leads(topic, *, providers=("crossref", "openalex"), request_json=_api_json):
    """Discover candidate URLs from two free academic indexes.

    Candidate metadata is unverified and each linked page must subsequently
    pass the existing public-URL and source-passage retrieval checks.
    """
    if not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 500:
        raise ValueError("Invalid discovery topic")
    if not providers or any(name not in _DISCOVERY_ENDPOINTS for name in providers):
        raise ValueError("Unknown research provider")
    groups, failures = [], []
    for name in providers:
        endpoint = _DISCOVERY_ENDPOINTS[name]
        query = ({"query.title": topic, "rows": 12} if name == "crossref"
                 else {"search": topic, "per-page": 12})
        url = endpoint + "?" + urlencode(query)
        try:
            payload = request_json(url)
            rows = _crossref_rows(payload) if name == "crossref" else _openalex_rows(payload)
            groups.append((name, list(rows)))
        except (OSError, ValueError, TypeError, UnicodeError, KeyError) as exc:
            failures.append(name + ": " + type(exc).__name__)
    candidates, seen, per_outlet = [], set(), {}
    # Interleave providers so one index cannot monopolize the candidate packet.
    for offset in range(20):
        for _name, rows in groups:
            if offset >= len(rows):
                continue
            row = rows[offset]
            parsed = urlsplit(row["url"])
            if (parsed.scheme != "https" or not parsed.hostname
                    or parsed.username or parsed.password or len(row["url"]) > 1000):
                continue
            key = row["url"].casefold()
            outlet = row["publisher"].casefold()
            if key in seen or per_outlet.get(outlet, 0) >= 2:
                continue
            seen.add(key)
            per_outlet[outlet] = per_outlet.get(outlet, 0) + 1
            candidates.append(row)
            if len(candidates) == 12:
                break
        if len(candidates) == 12:
            break
    if len({row["publisher"].casefold() for row in candidates}) < 3:
        raise ValueError("Discovery found fewer than three distinct scholarly outlets; supply vetted leads")
    return {"leads": validate_leads(candidates), "providers": [name for name, _ in groups],
            "provider_errors": failures,
            "limitations": ["Search metadata is not a verified source, publisher identity or fact check",
                            "Scholarly results may be paywalled, irrelevant or unsuitable for the topic"]}

def validate_leads(leads):
    if not isinstance(leads,list) or not 3<=len(leads)<=12:
        raise ValueError("Provide three to twelve independently sourced leads")
    normalized=[]
    required={"publisher","title","url"}
    for row in leads:
        if (not isinstance(row,dict) or not required.issubset(row)
                or set(row)-required-{"published_at"}):
            raise ValueError("Every source lead needs publisher, title and HTTPS URL")
        publisher,title,url=(row[key] for key in ("publisher","title","url"))
        if not isinstance(publisher,str) or not 1<=len(publisher.strip())<=120:
            raise ValueError("Invalid source publisher")
        if not isinstance(title,str) or not 1<=len(title.strip())<=240:
            raise ValueError("Invalid source title")
        if not isinstance(url,str) or not 1<=len(url)<=1000:
            raise ValueError("Invalid source URL")
        parts=urlsplit(url)
        if parts.scheme!="https" or not parts.hostname or parts.username or parts.password:
            raise ValueError("Source leads must use public HTTPS URLs")
        entry={"publisher":publisher.strip(),"title":title.strip(),"url":url}
        published=_provider_date(row.get("published_at"))
        if published:
            entry["published_at"]=published
        elif row.get("published_at"):
            raise ValueError("Invalid source publication date")
        normalized.append(entry)
    if len({row["publisher"].casefold() for row in normalized})<3:
        raise ValueError("At least three distinct publishers required")
    if len({row["url"] for row in normalized})!=len(normalized):
        raise ValueError("Source URLs must be distinct")
    return normalized


def collect(topic, *, fetcher=fetch_source_page, leads=None, discover=False,
            discovery_fetcher=None):
    if not isinstance(topic,str):
        raise ValueError("Topic must be text")
    topic=topic.strip()
    if not topic or len(topic)>500:
        raise ValueError("Topic must contain 1–500 characters")
    if type(discover) is not bool or (discover and leads is not None):
        raise ValueError("Discovery and manually vetted leads are mutually exclusive")
    discovery=None
    if discover:
        discovery = discover_leads(
            topic, request_json=discovery_fetcher or _api_json)
        leads=discovery["leads"]
    elif leads is None:
        leads=documentary_reference_leads(topic)
        if not leads:
            raise ValueError("No curated research leads for this topic; supply reviewed HTTPS source leads or enable discovery")
    else:
        leads=validate_leads(leads)
    fetch_errors=[]
    fetched_ok=[]
    def tracking_fetch(url):
        host=urlsplit(url).hostname or "?"
        try:
            page=fetcher(url)
        except ValueError as exc:
            fetch_errors.append(f"{host}: {exc}")
            raise
        fetched_ok.append(host)
        return page
    packet=documentary_source_packet(leads,tracking_fetch,topic=topic)
    publishers={row["publisher"].casefold() for row in packet}
    if len(publishers)<3:
        packet_hosts={urlsplit(row["url"]).hostname for row in packet}
        no_passage=[host for host in dict.fromkeys(fetched_ok)
                    if host not in packet_hosts]
        raise ValueError(
            "Fewer than three distinct publishers yielded relevant passages "
            f"({len(leads)} leads -> {len(packet)} with passages; "
            f"relevance misses: {no_passage or 'none'}; "
            f"fetch failures: {fetch_errors or 'none'})")
    limitations=["Retrieved passages are not semantic fact verification",
                 "Publication dates and claim support require editorial review"]
    if discovery is not None:
        limitations.extend(discovery["limitations"])
        limitations.extend("Provider error: " + error for error in discovery["provider_errors"])
    return {"topic":topic,"status":"REVIEW_REQUIRED","sources":packet,
            "discovery_providers":discovery["providers"] if discovery else [],
            "limitations":limitations}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic",required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--leads",type=Path,help="review-only manual source leads for an unlisted topic")
    parser.add_argument("--discover",action="store_true",
                        help="opt-in Crossref/OpenAlex research candidate discovery")
    args=parser.parse_args()
    provided=None
    if args.leads:
        if args.leads.stat().st_size>65536:
            raise ValueError("Source lead list too large")
        provided=json.loads(args.leads.read_text(encoding="utf-8"))
    packet=collect(args.topic,leads=provided,discover=args.discover)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as stream:
        json.dump(packet,stream,ensure_ascii=False,indent=2)
        stream.write("\n")

if __name__=="__main__":
    main()
