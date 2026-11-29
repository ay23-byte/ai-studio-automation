"""Retrieve documentary source text and test claim-to-passage traceability.

This module is intentionally conservative. A lexical match means only that the
retrieved page contains relevant wording; it is NOT a fact-check or truth verdict.
"""
from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import re
import socket
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAX_SOURCE_BYTES = 2_000_000
MAX_EXTRACTED_CHARS = 120_000
REQUEST_TIMEOUT_SECONDS = 18
USER_AGENT = "EngineeringPhysicsDocumentaryResearch/1.0 (+source-citation; contact: repository-maintainer)"
STOPWORDS = {
    "about", "after", "again", "also", "among", "because", "been", "before",
    "being", "between", "could", "does", "during", "each", "from", "have",
    "into", "itself", "more", "most", "other", "over", "same", "should",
    "some", "such", "than", "that", "their", "there", "these", "they",
    "this", "those", "through", "under", "using", "very", "were", "what",
    "when", "where", "which", "while", "with", "would", "your", "और",
    "का", "की", "के", "को", "से", "में", "पर", "है", "था", "थे", "एक",
}


class _TextExtractor(HTMLParser):
    BLOCKED = {"script", "style", "noscript", "svg", "canvas", "template"}
    BREAKS = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "section", "article"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.block_depth = 0
        self.title_depth = 0
        self.title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in self.BLOCKED:
            self.block_depth += 1
        if tag == "title":
            self.title_depth += 1
        if self.block_depth == 0 and tag in self.BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self.BLOCKED and self.block_depth:
            self.block_depth -= 1
        if tag == "title" and self.title_depth:
            self.title_depth -= 1
        if self.block_depth == 0 and tag in self.BREAKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.title_depth:
            self.title_parts.append(data)
        if self.block_depth == 0:
            cleaned = " ".join(data.split())
            if cleaned:
                self.parts.append(cleaned)


def _validate_public_url(url: str) -> str:
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only absolute HTTP(S) source URLs are allowed")
    if parsed.username or parsed.password:
        raise ValueError("Credentials in source URLs are not allowed")
    if parsed.port and parsed.port not in {80, 443}:
        raise ValueError("Non-standard source URL ports are not allowed")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ValueError("Local source hosts are not allowed")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, None)}
        except OSError as exc:
            raise ValueError(f"Source host DNS lookup failed: {exc}") from exc
    if not addresses:
        raise ValueError("Source host did not resolve")
    for address in addresses:
        if not address.is_global:
            raise ValueError(f"Source host resolves to a non-public address: {address}")
    return url


class _SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_public_url(urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_source_page(url: str, *, timeout: int = REQUEST_TIMEOUT_SECONDS,
                      max_bytes: int = MAX_SOURCE_BYTES) -> dict[str, Any]:
    """Fetch a public HTML/text source with SSRF guards, bounded size and timeout."""
    url = _validate_public_url(url)
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9"})
    opener = build_opener(_SafeRedirect())
    started = time.monotonic()
    try:
        with opener.open(request, timeout=timeout) as response:
            final_url = _validate_public_url(response.geturl())
            content_type = response.headers.get_content_type().lower()
            if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
                raise ValueError(f"Unsupported source content type: {content_type}")
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise ValueError(f"Source page exceeds {max_bytes} byte limit")
            charset = response.headers.get_content_charset() or "utf-8"
            decoded = body.decode(charset, errors="replace")
            if content_type == "text/plain":
                title, text = "", decoded
            else:
                parser = _TextExtractor()
                parser.feed(decoded)
                title = " ".join(" ".join(parser.title_parts).split())
                text = "\n".join(parser.parts)
            text = html.unescape(text)
            text = re.sub(r"[ \t]+", " ", text)
            text = re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_EXTRACTED_CHARS]
            if len(text) < 180:
                raise ValueError("Source page yielded too little readable text")
            return {
                "status": "retrieved",
                "requested_url": url,
                "final_url": final_url,
                "content_type": content_type,
                "http_status": int(response.status),
                "title_from_page": title[:500],
                "text": text,
                "text_chars": len(text),
                "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "fetch_seconds": round(time.monotonic() - started, 3),
            }
    except HTTPError as exc:
        raise ValueError(f"Source returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ValueError(f"Source retrieval failed: {exc}") from exc


def _tokens(value: str) -> list[str]:
    values = re.findall(r"[\w]+", str(value or "").lower(), flags=re.UNICODE)
    return [item for item in values if len(item) > 1 and item not in STOPWORDS and not item.isdigit()]


def _best_passage(claim: str, source_text: str) -> dict[str, Any]:
    terms = set(_tokens(claim))
    if len(terms) < 4:
        return {"score": 0.0, "matched_terms": [], "passage": ""}
    sentences = [part.strip() for part in re.split(r"(?<=[.!?।])\s+|\n+", source_text) if len(part.strip()) >= 35]
    best = {"score": 0.0, "matched_terms": [], "passage": ""}
    for index in range(len(sentences)):
        window = " ".join(sentences[index:index + 3])[:1800]
        found = sorted(term for term in terms if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", window.lower()))
        score = len(found) / max(len(terms), 1)
        if score > best["score"]:
            best = {"score": round(score, 4), "matched_terms": found, "passage": window}
    # Numbers and years are high-risk factual details: require each in the source.
    numbers = re.findall(r"(?<!\w)\d+(?:[.,]\d+)?%?(?!\w)", claim)
    missing_numbers = [number for number in numbers if number not in source_text]
    best["claim_numbers"] = numbers
    best["missing_numbers"] = missing_numbers
    if missing_numbers:
        best["score"] = min(best["score"], 0.49)
    return best


def audit_documentary_sources(script: dict[str, Any], build_dir: str | Path, *,
                              fetcher: Callable[[str], dict[str, Any]] = fetch_source_page,
                              minimum_match: float = 0.60) -> dict[str, Any]:
    """Fetch each cited source once and test every material claim against retrieved text."""
    root = Path(build_dir)
    root.mkdir(parents=True, exist_ok=True)
    source_rows = script.get("research_sources") or script.get("sources") or []
    claims = script.get("claims") or []
    by_id: dict[str, dict[str, Any]] = {}
    for index, source in enumerate(source_rows):
        if not isinstance(source, dict):
            continue
        source_id = str(source.get("source_id") or source.get("id") or f"S{index + 1}").strip()
        if source_id and source_id not in by_id:
            by_id[source_id] = source

    fetched: dict[str, dict[str, Any]] = {}
    source_results = []
    for source_id, source in by_id.items():
        url = str(source.get("url") or "").strip()
        row = {
            "source_id": source_id,
            "title": str(source.get("title") or "")[:500],
            "publisher": str(source.get("publisher") or "")[:240],
            "url": url,
        }
        try:
            page = fetcher(url)
            fetched[source_id] = page
            row.update({
                "status": "retrieved",
                "final_url": page.get("final_url") or url,
                "page_title": page.get("title_from_page") or "",
                "content_type": page.get("content_type") or "",
                "http_status": page.get("http_status"),
                "text_chars": int(page.get("text_chars") or len(page.get("text") or "")),
                "content_sha256": page.get("content_sha256") or hashlib.sha256(str(page.get("text") or "").encode()).hexdigest(),
                "fetch_seconds": page.get("fetch_seconds"),
            })
        except Exception as exc:
            row.update({"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:700]})
        source_results.append(row)

    claim_results = []
    for index, claim in enumerate(claims):
        if not isinstance(claim, dict):
            continue
        claim_id = str(claim.get("claim_id") or claim.get("id") or f"C{index + 1}").strip()
        claim_text = " ".join(str(claim.get("text") or claim.get("claim") or "").split())
        refs = claim.get("source_ids") or []
        if isinstance(refs, str):
            refs = [refs]
        refs = [str(ref) for ref in refs]
        candidates = []
        for source_id in refs:
            page = fetched.get(source_id)
            if not page or not page.get("text"):
                continue
            match = _best_passage(claim_text, str(page["text"]))
            candidates.append({
                "source_id": source_id,
                "match_score": match["score"],
                "matched_terms": match["matched_terms"],
                "missing_numbers": match.get("missing_numbers", []),
                "passage": match["passage"][:1200],
            })
        candidates.sort(key=lambda row: row["match_score"], reverse=True)
        best = candidates[0] if candidates else None
        supported = bool(best and best["match_score"] >= minimum_match and not best["missing_numbers"])
        claim_results.append({
            "claim_id": claim_id,
            "claim_text": claim_text,
            "source_ids": refs,
            "status": "source_text_supported" if supported else "source_text_not_found",
            "best_match_score": best["match_score"] if best else 0.0,
            "best_source_id": best["source_id"] if best else None,
            "missing_claim_numbers": best["missing_numbers"] if best else [],
            "matched_terms": best["matched_terms"] if best else [],
            "supporting_passage": best["passage"] if best else "",
            "candidate_matches": candidates[:5],
        })

    supported_count = sum(row["status"] == "source_text_supported" for row in claim_results)
    failed_sources = sum(row["status"] == "failed" for row in source_results)
    unsupported_claims = len(claim_results) - supported_count
    report = {
        "schema_version": 1,
        "created_at_epoch": int(time.time()),
        "status": "PASS" if source_results and claim_results and not failed_sources and not unsupported_claims else "BLOCKED",
        "source_count": len(source_results),
        "retrieved_source_count": len(source_results) - failed_sources,
        "failed_source_count": failed_sources,
        "claim_count": len(claim_results),
        "source_text_supported_claim_count": supported_count,
        "unsupported_claim_count": unsupported_claims,
        "minimum_match_threshold": minimum_match,
        "sources": source_results,
        "claims": claim_results,
        "limitations": [
            "Lexical source-text matching is a traceability aid, not semantic fact-checking.",
            "A matching passage does not prove that the source is authoritative, current, unbiased or correct.",
            "A claim may be supported by a table, image, PDF or dataset that this HTML/text extractor cannot interpret.",
            "Human editorial review remains required for contested, causal, interpretive, legal, medical or high-impact claims.",
        ],
    }
    output = root / "research_source_text_audit.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
