r"""Optional paid search-demand signals and honest topic ranking.

Search demand comes from DataForSEO through the same Google Ads search-volume
endpoint that OpenSEO calls (upstream @ 0c8af8d2, src/server/lib/dataforseo/google-ads.ts):

* ``POST https://api.dataforseo.com/v3/keywords_data/google_ads/search_volume/live``
* ``Authorization: Basic <DATAFORSEO_API_KEY>`` (the value is the base64 credential DataForSEO shows)
* Body: ``[{"keywords": [...], "location_code": 2356, "language_code": "en"}]``
  (2356 = India, from upstream ``src/shared/keyword-locations.ts``)
* Success: response ``status_code == 20000`` and task ``status_code == 20000``.

This is a paid, metered API. It stays disabled unless ``STUDIO_AUTHORIZE_DATAFORSEO_KEYWORD_VOLUME=1``
(derived from the provider id by ``ProviderSpec.authorization_variable``) and ``DATAFORSEO_API_KEY`` are both set. The cost per request is not published in this
repository, so under any cost cap it is refused (fail closed).

Honesty rules:

* A keyword with no returned ``search_volume`` is *unmeasured*, never zero.
* Editorial scores (audience, educational value, …) are estimates supplied by the caller.
  They are labelled as such and never presented as search data.
* Ranking renormalizes weights over the signals that are actually present and reports
  which signals were missing, so unmeasured demand cannot inflate or deflate a topic.
* Web-search volume is never presented as native YouTube search or audience data.
* The emoji screen uses explicit code-point ranges. Upstream uses ``\p{Extended_Pictographic}``,
  which Python's ``re`` cannot express, so an unusual pictograph outside those ranges can still
  reach the endpoint and fail that batch. The caller sees the envelope error, never a silent zero.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from core import provider_runtime as pr

DATAFORSEO_BASE_URL = "https://api.dataforseo.com"
SEARCH_VOLUME_PATH = "/v3/keywords_data/google_ads/search_volume/live"
INDIA_LOCATION_CODE = 2356
SUCCESS_CODE = 20000
MAX_KEYWORDS_PER_REQUEST = 100  # local batch cap, not an upstream limit
_BAD_KEYWORD_CHARS = re.compile(r"[!@%,*(){}<>|^~;=?`]|[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_CHANNEL_SCOPED_SIGNALS = ("audience_relevance", "educational_value", "timeliness", "novelty",
                           "channel_relevance", "source_availability", "visual_potential",
                           "research_feasibility")

EDITORIAL_SIGNALS = _CHANNEL_SCOPED_SIGNALS  # public names; scored from the topic's own fields, never paid data

# Weights sum to 1.0 over the full signal set; absent signals are dropped and the rest renormalized.
DEFAULT_WEIGHTS: dict[str, float] = {
    "search_demand": 0.20,
    "competition": 0.10,
    "audience_relevance": 0.15,
    "educational_value": 0.12,
    "timeliness": 0.08,
    "novelty": 0.10,
    "channel_relevance": 0.08,
    "source_availability": 0.07,
    "visual_potential": 0.05,
    "research_feasibility": 0.05,
}


def keyword_problem(keyword: str) -> str | None:
    """Mirror the input rules that make Google Ads search_volume reject a whole batch."""
    text = keyword.strip()
    if not text:
        return "empty keyword"
    if len(text) > 80:
        return "longer than 80 characters"
    if len(text.split()) > 10:
        return "more than 10 words"
    if _BAD_KEYWORD_CHARS.search(text):
        return "contains characters the search-volume endpoint rejects"
    return None


def search_volume_request(keywords: Sequence[str], *, location_code: int = INDIA_LOCATION_CODE,
                          language_code: str = "en") -> tuple[list[str], list[dict], list[dict]]:
    """Return (accepted keywords, request body, rejected keywords). Rejected keywords are never sent."""
    accepted: list[str] = []
    rejected: list[dict] = []
    seen: set[str] = set()
    for raw in keywords:
        text = str(raw).strip()
        problem = keyword_problem(text)
        if problem:
            rejected.append({"keyword": text[:80], "reason": problem})
            continue
        key = text.lower()
        if key not in seen:
            seen.add(key)
            accepted.append(text)
    accepted = accepted[:MAX_KEYWORDS_PER_REQUEST]
    body = [{"keywords": accepted, "location_code": location_code, "language_code": language_code}]
    return accepted, body, rejected


def parse_search_volume(payload: Any, requested: Sequence[str], *, retrieved_at: str | None = None) -> dict[str, dict]:
    """Turn a DataForSEO response into per-keyword demand records. Missing volume stays unmeasured."""
    if not isinstance(payload, dict) or payload.get("status_code") != SUCCESS_CODE:
        raise pr.InvalidOutput("search-volume response was not a successful envelope")
    tasks = payload.get("tasks")
    if not isinstance(tasks, list) or not tasks or not isinstance(tasks[0], dict):
        raise pr.InvalidOutput("search-volume response has no task")
    task = tasks[0]
    if task.get("status_code") != SUCCESS_CODE:
        raise pr.InvalidOutput(f"search-volume task failed: {str(task.get('status_message', ''))[:120]}")
    stamp = retrieved_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    results = task.get("result") or []
    by_keyword: dict[str, dict] = {}
    for item in results if isinstance(results, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("keyword"), str):
            continue
        volume = item.get("search_volume")
        competition = item.get("competition")
        by_keyword[item["keyword"].strip().lower()] = {
            "search_volume": int(volume) if isinstance(volume, (int, float)) and not isinstance(volume, bool)
            and volume >= 0 else None,
            "competition_bucket": competition if competition in ("LOW", "MEDIUM", "HIGH") else None,
            "cpc_usd": item.get("cpc") if isinstance(item.get("cpc"), (int, float)) else None,
        }
    records: dict[str, dict] = {}
    for keyword in requested:
        found = by_keyword.get(keyword.strip().lower(), {})
        volume = found.get("search_volume")
        records[keyword] = {
            "measured": volume is not None,
            "search_volume": volume,
            "competition_bucket": found.get("competition_bucket"),
            "cpc_usd": found.get("cpc_usd"),
            "source": "dataforseo:google_ads:search_volume",
            "location_code": INDIA_LOCATION_CODE,
            "language_code": "en",
            "retrieved_at": stamp,
            "web_search_volume_not_youtube": True,
        }
    return records


def _post_json(session: Any, url: str, headers: Mapping[str, str], body: Any, timeout: float) -> Any:
    import requests

    try:
        response = session.request("POST", url, headers=dict(headers), json=body, timeout=timeout)
    except requests.exceptions.ConnectionError as exc:
        # Nothing was sent, so a retry cannot double-bill.
        raise pr.TransientFailure(f"DataForSEO connection failed: {type(exc).__name__}") from exc
    except requests.exceptions.RequestException as exc:
        # A read timeout may follow a billed request: never retry automatically.
        raise pr.ProviderError(f"DataForSEO request failed: {type(exc).__name__}", retryable=False) from exc
    if response.status_code == 429:
        raise pr.RateLimited("DataForSEO rate limit reached", status=429)
    if response.status_code in (500, 502, 503, 504):
        raise pr.TransientFailure(f"DataForSEO returned HTTP {response.status_code}", status=response.status_code)
    if response.status_code in (401, 403):
        raise pr.AuthenticationFailure(f"DataForSEO rejected the credential (HTTP {response.status_code})",
                                       status=response.status_code)
    if response.status_code != 200:
        raise pr.InvalidRequest(f"DataForSEO returned HTTP {response.status_code}", status=response.status_code)
    try:
        return response.json()
    except ValueError as exc:
        raise pr.InvalidOutput("DataForSEO returned a non-JSON body") from exc


def fetch_search_volume(runtime: pr.ProviderRuntime, keywords: Sequence[str], *, session: Any | None = None,
                        provider_id: str = "dataforseo-keyword-volume") -> dict:
    """Measured demand for keywords through the shared runtime. Raises ProviderUnavailable when disabled."""
    accepted, body, rejected = search_volume_request(keywords)
    if not accepted:
        return {"records": {}, "rejected": rejected, "accepted": [], "signature": None,
                "from_cache": False, "attempts": 0}
    api_key = runtime.env.get("DATAFORSEO_API_KEY", "").strip()
    if session is None:
        import requests  # local import keeps the module importable without network libraries

        session = requests.Session()

    def operation(request: Mapping[str, Any], *, timeout: float) -> dict:
        headers = {"Authorization": f"Basic {api_key}", "Content-Type": "application/json",
                   "Accept": "application/json"}
        payload = _post_json(session, DATAFORSEO_BASE_URL + SEARCH_VOLUME_PATH, headers,
                             request["body"], timeout)
        return {"records": parse_search_volume(payload, request["keywords"]), "payload_status": payload.get("status_code")}

    request = {"keywords": accepted, "body": body, "location_code": INDIA_LOCATION_CODE}
    result = runtime.call(provider_id, request, operation, validate=_validate_records)
    return {"records": result.value["records"], "accepted": accepted, "rejected": rejected,
            "signature": result.signature, "from_cache": result.from_cache, "attempts": result.attempts}


def _validate_records(value: Any) -> None:
    if not isinstance(value, dict) or not isinstance(value.get("records"), dict):
        raise pr.InvalidOutput("demand records are malformed")


def dataforseo_spec() -> pr.ProviderSpec:
    return pr.ProviderSpec(
        provider_id="dataforseo-keyword-volume",
        kind="seo",
        version="dataforseo-google-ads-search-volume-live@v3",
        license="DataForSEO commercial API terms (account holder's agreement); terms not reviewed here",
        commercial_use=None,
        cost_class="paid_metered",
        hardware="remote",
        languages=frozenset({"english", "hinglish"}),  # requests use language_code 'en' only
        required_env=("DATAFORSEO_API_KEY",),
        requires_authorization=True,
        timeout_seconds=30.0,
        max_attempts=2,
        max_total_seconds=120.0,
        priority=50,
        cacheable=False,
        estimated_cost_usd=None,
        upstream="https://github.com/every-app/open-seo@0c8af8d2",
    )


def free_editorial_spec() -> pr.ProviderSpec:
    """Always-available fallback: no measured demand, editorial scores only."""
    return pr.ProviderSpec(
        provider_id="editorial-topic-scoring",
        kind="seo",
        version="local-rules@1",
        license="project code",
        commercial_use=True,
        cost_class="local",
        hardware="cpu",
        languages=frozenset({"english", "hindi", "hinglish"}),
        priority=900,
    )


# --------------------------------------------------------------------------- #
# Ranking
# --------------------------------------------------------------------------- #
def _unit(value: Any) -> float | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)) or not 0.0 <= float(value) <= 1.0:
        raise ValueError("editorial signals must be numbers between 0 and 1 or None")
    return float(value)


def demand_score(volume: int | None) -> float | None:
    """Log-scaled 0..1 score. ``None`` means unmeasured. Caps at 100k searches per month."""
    if volume is None:
        return None
    return min(1.0, math.log10(1 + max(0, volume)) / math.log10(1 + 100_000))


_COMPETITION_SCORE = {"LOW": 0.9, "MEDIUM": 0.5, "HIGH": 0.1}  # higher = less competition


def rank_topics(candidates: Sequence[Mapping[str, Any]], *, demand: Mapping[str, Mapping[str, Any]] | None = None,
                weights: Mapping[str, float] = DEFAULT_WEIGHTS) -> list[dict]:
    """Rank candidate topics. Returns scores, the signals used and the signals that were missing."""
    demand = demand or {}
    ranked: list[dict] = []
    for candidate in candidates:
        title = str(candidate.get("title") or "").strip()
        if not title:
            raise ValueError("every candidate needs a title")
        keyword = str(candidate.get("keyword") or title)
        signals: dict[str, float | None] = {name: _unit(candidate.get(name)) for name in _CHANNEL_SCOPED_SIGNALS}
        record = demand.get(keyword) or {}
        signals["search_demand"] = demand_score(record.get("search_volume")) if record.get("measured") else None
        bucket = record.get("competition_bucket")
        signals["competition"] = _COMPETITION_SCORE.get(bucket) if bucket else None

        present = {name: value for name, value in signals.items() if value is not None and name in weights}
        missing = sorted(name for name in weights if name not in present)
        total_weight = sum(weights[name] for name in present)
        score = (sum(weights[name] * value for name, value in present.items()) / total_weight
                 if total_weight > 0 else 0.0)
        measured_weight = sum(weights[name] for name in present if name in ("search_demand", "competition"))
        ranked.append({
            "title": title,
            "keyword": keyword,
            "score": round(score, 4),
            "signals": {k: (round(v, 4) if v is not None else None) for k, v in signals.items()},
            "missing_signals": missing,
            "demand_measured": bool(record.get("measured")),
            "score_basis": "measured_demand_and_editorial" if measured_weight > 0 else "editorial_only",
            "confidence": round(sum(weights[n] for n in present) / sum(weights.values()), 4),
            "demand_source": record.get("source") if record.get("measured") else None,
        })
    ranked.sort(key=lambda item: (-item["score"], item["title"]))
    return ranked


def editorial_score(candidate: Mapping[str, Any]) -> float:
    """Score one topic from editorial signals only. No demand data, so no paid call is made.

    A candidate with no editorial signals scores 0.0. Callers must treat that as "no information".
    """
    return float(rank_topics([{
        "title": candidate.get("title") or candidate.get("topic") or "",
        **{name: candidate[name] for name in EDITORIAL_SIGNALS if name in candidate},
    }])[0]["score"])


def build_seo_registry(env: Mapping[str, str] | None = None) -> pr.ProviderRegistry:
    """Registry for SEO providers. The paid provider is registered but never enabled by default."""
    return pr.ProviderRegistry([dataforseo_spec(), free_editorial_spec()])
