"""Autonomous daily news Short: discover → corroborate → script → render → PRIVATE upload.

Root cause addressed: the scheduled news workflow only collected RSS headlines.
Every later step (selection, drafting, asset prep, render, upload) needed a
person to edit JSON and dispatch four more workflows, so no news Short was ever
produced automatically.

This path is deliberately conservative and fails closed:

* A story is eligible only if the existing source gate
  (``core.news_source_verification``) accepts it: one Tier-1 primary source or
  two independent eligible publishers including a Tier-2 outlet, all fresh.
* Sensitive subjects (deaths, crime, courts, elections, communal or military
  conflict, health scares, named allegations) are never auto-produced; they stay
  in the human review queue.
* The script may only restate what the corroborating headlines/summaries say,
  with spoken attribution. Every number in the script must appear in the source
  text, otherwise the script is rejected.
* The result is uploaded PRIVATE. Making it public is always a human decision.

If no story passes, nothing is produced and the run ends successfully with a
notification: "no publishable story" is a correct outcome, not a failure.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

from core import config as cfg
from core import dedupe
from core.news_editorial import cluster_candidates, rank_clusters
from core.news_source_verification import classify_source, verify_fact_sources

KIND = "news_short"

# Subjects that need a human editor. Matched on whole words in headlines/summaries.
SENSITIVE_TERMS = (
    "dead", "death", "deaths", "dies", "died", "killed", "kills", "murder", "murdered", "suicide",
    "rape", "raped", "assault", "molest", "abuse", "kidnap", "kidnapped", "stabbed", "shot", "shooting",
    "blast", "bomb", "terror", "terrorist", "militant", "attack", "attacks", "war", "airstrike", "airstrikes", "air strike", "air strikes", "bombs", "bombing", "missile", "missiles",
    "riot", "riots", "communal", "lynch", "lynching", "mob", "hindu", "muslim", "christian", "sikh",
    "caste", "dalit", "mosque", "temple", "church", "blasphemy",
    "arrest", "arrested", "accused", "alleged", "allegedly", "fir", "chargesheet", "court", "verdict",
    "convicted", "bail", "cbi", "scam", "fraud", "raid", "raids",
    "election", "elections", "poll", "polls", "vote", "votes", "bjp", "congress", "aap", "tmc", "minister",
    "outbreak", "virus", "pandemic", "epidemic", "cancer", "vaccine",
    "crash", "crashes", "derail", "derailed", "collapse", "collapsed", "fire", "flood", "floods",
    "earthquake", "cyclone", "landslide", "stampede", "accident", "injured", "casualties", "victim", "victims",
    "sex", "porn", "nude", "minor", "child",
)
_SENSITIVE = re.compile(r"(?<![a-z])(" + "|".join(map(re.escape, SENSITIVE_TERMS)) + r")(?![a-z])", re.I)

ATTRIBUTION_MARKERS = ("according to", "the available reporting says", "reports", "reported", "as per", "ke mutabik", "ke anusaar",
                       "ke anusar", "ki report", "के अनुसार", "के मुताबिक", "के मुताबिक़", "की रिपोर्ट")
_ATTRIBUTION = re.compile(
    r"(?<![\wऀ-ॣ])(?:" + "|".join(re.escape(item) for item in ATTRIBUTION_MARKERS)
    + r")(?![\wऀ-ॣ])", re.I)
SENSATIONAL = re.compile(r"\b(shocking|you won'?t believe|exposed|destroyed|slams|sansani|breaking)\b", re.I)


class NoPublishableStory(RuntimeError):
    """No candidate cleared the source and safety gates (a normal outcome)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _published_iso(raw: str) -> str:
    """RSS dates are RFC 822; the source gate expects ISO 8601."""
    if not raw:
        return ""
    try:
        moment = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        try:
            moment = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


def _source_url(item: dict) -> str:
    """The publisher's own address (aggregator redirect links prove nothing)."""
    publisher_url = str(item.get("publisher_url") or "").strip()
    if publisher_url:
        return publisher_url
    url = str(item.get("url") or "")
    host = (urlparse(url).hostname or "").lower()
    return "" if host.endswith("news.google.com") else url


def _article_link(source: dict) -> str:
    """Prefer the publisher's article permalink when the feed provides one."""
    direct = source.get("url") or source.get("publisher_url") or ""
    link = source.get("link") or ""
    if urlparse(direct).path.strip("/"):
        return direct
    return link or direct


def _clean_headline(title: str, publisher: str = "") -> str:
    """Aggregators append " - Publisher" to titles; remove only that exact suffix."""
    title = str(title or "").strip()
    suffix = " - " + str(publisher or "").strip()
    if len(suffix) > 3 and title.lower().endswith(suffix.lower()):
        title = title[: -len(suffix)].rstrip()
    return title


def is_sensitive(text: str, ignore=()) -> str | None:
    """First sensitive term in ``text``; publisher names ("The Hindu") are ignored."""
    text = str(text or "")
    for name in sorted({str(n) for n in ignore if str(n).strip()}, key=len, reverse=True):
        text = re.sub(re.escape(name), " ", text, flags=re.I)
    match = _SENSITIVE.search(text)
    return match.group(1).lower() if match else None


INDIA_GEO_TERMS = (
    "india", "indian", "new delhi", "delhi", "mumbai", "maharashtra", "uttar pradesh",
    "uttarakhand", "himachal", "shimla", "lucknow", "bengaluru", "bangalore", "chennai",
    "hyderabad", "kolkata", "jaipur", "ahmedabad", "gujarat", "rajasthan", "punjab",
    "haryana", "bihar", "jharkhand", "odisha", "assam", "kerala", "karnataka",
    "madhya pradesh", "chhattisgarh", "telangana", "andhra pradesh", "goa", "sikkim",
    "manipur", "meghalaya", "mizoram", "nagaland", "tripura", "arunachal", "ladakh",
    "jammu and kashmir", "isro", "rbi", "supreme court of india", "lok sabha", "rajya sabha",
)


def classify_story_region(text: str) -> str:
    """Conservative geography label for a 50/50 editorial mix, not a truth claim."""
    value = str(text or "").lower()
    for term in INDIA_GEO_TERMS:
        if re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", value):
            return "india"
    return "world"


def _region_history_path(state_dir: Path) -> Path:
    return state_dir / "region_mix.json"


def _read_region_history(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("entries", []) if isinstance(data, dict) else []
        return [x for x in rows if x.get("region") in {"india", "world"}][-30:]
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def _target_region(history: list[dict]) -> str:
    india = sum(1 for row in history if row.get("region") == "india")
    world = sum(1 for row in history if row.get("region") == "world")
    return "india" if india <= world else "world"


def _record_region(path: Path, region: str, title: str) -> None:
    rows = _read_region_history(path)
    rows.append({"region": region, "title": title, "created_at": _now().isoformat()})
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"version": 1, "entries": rows[-30:]}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def evaluate_cluster(cluster: dict, by_id: dict, now: datetime | None = None) -> dict:
    """Run the deterministic source gate on one headline cluster."""
    items = [by_id[i] for i in cluster.get("candidate_ids", []) if i in by_id]
    sources = []
    for index, item in enumerate(items, 1):
        url = _source_url(item)
        sources.append({
            "source_id": f"S{index}", "url": url, "link": item.get("url", ""),
            "publisher": item.get("publisher", ""),
            "title": _clean_headline(item.get("title", ""), item.get("publisher", "")),
            "text_snippet": item.get("summary", ""),
            "published": _published_iso(item.get("published", "")),
            "candidate_id": item.get("id"),
            "tier": classify_source({"url": url}) if url else "unknown",
        })
    fact = {"fact": cluster.get("cluster_title", ""), "source_ids": [s["source_id"] for s in sources]}
    gate = verify_fact_sources(fact, sources, breaking=True, now=now or _now())
    combined = " ".join(f"{s['title']} {s['text_snippet']}" for s in sources)
    sensitive = is_sensitive(combined, ignore=[s["publisher"] for s in sources])
    accepted_ids = {s["source_id"] for s in gate.get("sources", [])}
    return {
        "cluster_id": cluster.get("cluster_id"),
        "headline": next((s["title"] for s in sources if s["source_id"] in accepted_ids),
                         sources[0]["title"] if sources else str(cluster.get("cluster_title", ""))),
        "sources": [s for s in sources if s["source_id"] in accepted_ids],
        "all_sources": sources, "gate": gate, "sensitive_term": sensitive,
        "eligible": bool(gate.get("ok")) and not sensitive,
        "reason": ("sensitive subject requires a human editor: '%s'" % sensitive) if sensitive
                  else gate.get("reason", ""),
        "discovery_priority_score": cluster.get("discovery_priority_score", 0),
        "youtube_trend_score": max((float(by_id.get(i, {}).get("youtube_trend_score", 0) or 0)
                                    for i in cluster.get("candidate_ids", [])), default=0.0),
        "youtube_trend_matches": next((by_id.get(i, {}).get("youtube_trend_matches", [])
                                       for i in cluster.get("candidate_ids", [])
                                       if by_id.get(i, {}).get("youtube_trend_matches")), []),
        "region": classify_story_region(combined),
    }


def select_story(candidates: list[dict], ledger: dedupe.Ledger | None = None,
                 now: datetime | None = None, target_region: str | None = None) -> tuple[dict | None, list[dict]]:
    """Return (best eligible story or None, audit trail of every cluster considered)."""
    ledger = ledger or dedupe.Ledger()
    by_id = {item["id"]: item for item in candidates if item.get("id")}
    ranked = rank_clusters(cluster_candidates(candidates), candidates)
    # Trend metadata is only a discovery signal. It never bypasses source checks.
    def priority(cluster):
        items = [by_id[i] for i in cluster.get("candidate_ids", []) if i in by_id]
        combined = " ".join(str(x.get("title", "")) + " " + str(x.get("summary", "")) for x in items)
        region = classify_story_region(combined)
        trend = max((float(x.get("youtube_trend_score", 0) or 0) for x in items), default=0.0)
        return (0 if target_region and region == target_region else 1, -trend,
                -float(cluster.get("discovery_priority_score", 0)))
    ranked.sort(key=priority)
    audit, chosen = [], None
    for cluster in ranked:
        result = evaluate_cluster(cluster, by_id, now)
        refs = [s["candidate_id"] for s in result["all_sources"] if s.get("candidate_id")]
        duplicate = dedupe.find_duplicate(KIND, result["headline"], source_refs=refs, ledger=ledger)
        if duplicate:
            result["eligible"] = False
            result["reason"] = f"already covered: {duplicate.get('match')}"
        audit.append({
            **{k: result[k] for k in ("cluster_id", "headline", "eligible", "reason", "sensitive_term")},
            "publishers": sorted({s["publisher"] for s in result["all_sources"]}),
            "region": result["region"], "youtube_trend_score": result["youtube_trend_score"],
            "youtube_trend_matches": result["youtube_trend_matches"],
            "sources": [{
                "publisher": source["publisher"], "title": source["title"],
                "url": _article_link(source),
                "published": source["published"], "tier": source["tier"],
                "summary": source["text_snippet"],
            } for source in result["all_sources"]],
            "source_gate": result["gate"],
        })
        if result["eligible"] and chosen is None:
            result["source_refs"] = refs
            chosen = result
    return chosen, audit


# --- script -----------------------------------------------------------------

NEWS_PROMPT = """You are the senior output editor and on-air writer for a credible, independent television newsroom. Write a broadcast-ready news bulletin for the YouTube channel "{channel}". This is journalism, not a creator reaction video, headline-reading exercise, or generic AI summary.

EDITORIAL STANDARD
- Sound like an experienced news anchor: direct, composed, precise, fluent when read aloud. Use natural spoken {language_rule}
- Lead with the most important verified development. Answer what happened, who or what is involved, and where only when the supplied evidence establishes those details.
- Build a coherent story, not a sequence of paraphrased headlines. Each scene must add a distinct piece of verified information.
- Attribute claims naturally without reading out publisher names, website names, URLs, domains, RSS labels or citation metadata. Use conversational phrases such as "according to the reports" or "the available reporting says". Keep publisher names and clickable source URLs in the video description and source metadata only.
- Explain context or significance only when the supplied evidence supports it. If it does not, say what the available reporting has not established. Never manufacture context to fill time.
- Distinguish confirmed facts from claims, estimates and unknowns. Preserve qualifiers such as "the agency says" or "according to the report". Never say "dot com", "visit this website", a URL, or a source-domain name aloud.
- Use a restrained, factual tone. No hype, clickbait, emotional manipulation, speculation, editorial opinion, prediction or unsupported cause-and-effect.
- Do not call a story "breaking" or "developing" unless the source evidence explicitly establishes that status.
- Do not use filler such as "the same development", "more details are expected", "stay tuned", "here is what you need to know", or "this is a developing report".
- Do not invent quotes, eyewitnesses, officials, dates, locations, numbers, motives, reactions, consequences or background.
- If the evidence is too thin to support a coherent bulletin, return a short, transparent script that says what is confirmed and what is not known. Never pad it.

STORY STRUCTURE
Write 4-5 scenes, normally 65-95 spoken words total:
1. THE LEAD: a crisp, specific first sentence with the verified news. No greeting or clickbait hook.
2. THE DETAILS: add the strongest concrete detail available in the source summaries.
3. THE CONFIRMATION: show what the second independent publisher confirms or adds. Do not pretend two similar headlines prove details they do not contain.
4. THE CONTEXT: explain why it matters only if evidence supports that explanation; otherwise state the key information that remains unconfirmed.
5. THE CLOSE (optional): one concise factual wrap-up and a restrained follow prompt of no more than six words. Do not use a generic CTA if the story is too sensitive or unresolved.

FORMAT
- Each scene: 10-22 spoken words where the evidence allows; never add unsupported words just to hit a count.
- "say": exact anchor narration. "caption": concise subtitle matching the spoken meaning, not a second headline.
- "label": 1-3 short words, maximum 22 characters.
- "image": a scene-specific English visual direction for illustrative B-roll. Clearly illustrative; do not depict an unverified event, real person, logo or fabricated evidence.
- "keywords": 2-4 precise English stock-footage search terms for that scene. Avoid generic newsroom imagery unless the scene is actually about the newsroom.
- Use the requested language consistently in narration, captions, title, hook and labels.
- Title: accurate, specific, neutral, maximum 80 characters. No clickbait.

EVIDENCE — THE ONLY FACTUAL BASIS
{evidence}

Return ONLY valid JSON:
{{"title":"Neutral, specific headline","hook":"Short factual lead, max 50 chars","category":"news","scenes":[{{"say":"...","caption":"...","label":"...","image":"...","keywords":["..."]}}]}}"""

_LANGUAGE_RULES = {
    "english": "Natural spoken English for narration and captions.",
    # The previous wording ("familiar English ... terms, names and official terms
    # in Latin script") instructed exactly the shape the narration gate rejects:
    # a lone Latin word inside a Hindi sentence. Every scheduled Hinglish news
    # run from 52409056749 back was skipped on that rule and never produced a
    # video, so the instruction now states the gate's actual contract.
    "hinglish": (
        "Natural Indian newsroom Hinglish. Hindi grammar and connectors in Devanagari. "
        "English loanwords, technical terms, official names and abbreviations that sit "
        "INSIDE a Hindi sentence are spelled in Devanagari (ओटीपी, यूपीआई, जीडीपी, नासा) and "
        "never left as a single Latin word. Latin script is used only for a complete English "
        "sentence or an English phrase of two or more words. Every spoken scene needs at "
        "least two Hindi words in Devanagari and at least two English words in Latin script "
        "(those English words come from whole phrases or sentences, never from a lone word). "
        "Rhythm example: 'सरकार ने नया नियम लागू किया है। The new rule applies from next "
        "month.' Blend both naturally like a confident professional Indian news anchor. "
        "Avoid forced slang, meme language, stiff translations and excessive English."
    ),
    "hindi": "Natural Devanagari Hindi narration; captions in the same language.",
}


def _evidence_text(story: dict) -> str:
    lines = []
    for source in story["sources"]:
        line = f"- [{source['publisher']}] {source['title']}"
        if source.get("text_snippet"):
            line += f" — {source['text_snippet'][:300]}"
        lines.append(line)
    return "\n".join(lines)


# Longest complete unit first. Speed must not be consumed as distance.
_UNIT_GROUPS = {
    "%": ("percent", "per cent", "प्रतिशत"),
    "lakh": ("lakhs", "लाख"), "crore": ("crores", "करोड़"),
    "thousand": ("हज़ार", "हजार"), "million": (), "billion": (), "trillion": (),
    "km/h": ("km per hour", "kph", "kilometres per hour", "kilometers per hour",
             "किलोमीटर प्रति घंटा"),
    "km": ("kilometre", "kilometres", "kilometer", "kilometers", "किलोमीटर"),
    "kg": ("kilogram", "kilograms", "किलोग्राम"),
    "m": ("metre", "metres", "meter", "meters", "मीटर"),
    "mm": ("millimetre", "millimetres", "millimeter", "millimeters", "मिलीमीटर"),
}
_UNIT_NAMES = {name: unit for unit, aliases in _UNIT_GROUPS.items() for name in (unit, *aliases)}
_UNIT_PATTERN = "|".join(re.escape(name).replace(r"\ ", r"\s+")
                         for name in sorted(_UNIT_NAMES, key=len, reverse=True))
_QUANTITY = re.compile(
    r"(?P<sign>(?<!\w)[−-])?(?P<currency>[₹$€£])?\s*(?P<number>\d+(?:,\d+)*(?:\.\d+)?)"
    r"(?:\s*(?P<unit>%|(?:" + _UNIT_PATTERN + r")(?![\w\u0900-\u0963])))?", re.I)


def _quantities(value):
    for match in _QUANTITY.finditer(str(value or "")):
        number = "".join(str(int(d)) if d.isdecimal() else d
                         for d in match["number"].replace(",", ""))
        unit = " ".join((match["unit"] or "").lower().split())
        sign = "-" if match["sign"] else ""
        yield sign + (match["currency"] or "") + number + _UNIT_NAMES.get(unit, unit)


def _news_fields(script):
    for name in ("title", "hook", "cta"):
        yield name, str(script.get(name) or "")
    for i, scene in enumerate(script.get("scenes") or [], 1):
        if isinstance(scene, dict):
            for name in ("say", "caption", "label"):
                yield f"scene_{i}.{name}", str(scene.get(name) or "")


def quantity_evidence(script, story):
    """Match a complete quantity to one excerpt. This cannot verify its context."""
    support = {}
    for index, source in enumerate(story["sources"], 1):
        # The writer sees at most 300 snippet characters. A publisher name
        # or a number in another record cannot supply a unit.
        for excerpt in (source.get("title"), str(source.get("text_snippet") or "")[:300]):
            for quantity in _quantities(excerpt):
                support.setdefault(quantity, set()).add(index)
    return [{"field": field, "quantity": q, "source_indices": sorted(support.get(q, ()))}
            for field, value in _news_fields(script) for q in dict.fromkeys(_quantities(value))]


def validate_news_script(script: dict, story: dict, language: str = "english") -> list[str]:
    """Deterministic grounding checks; returns a list of problems (empty = accepted)."""
    from core.content_qa import validate_shorts_script
    problems = list(validate_shorts_script(script, language)["issues"])
    scenes = [s for s in script.get("scenes", []) if isinstance(s, dict)]
    spoken = " ".join(str(s.get("say") or "") for s in scenes)
    everything = " ".join(value for _, value in _news_fields(script))
    lowered = spoken.lower()
    publishers = [str(s["publisher"]) for s in story["sources"] if s.get("publisher")]
    if not _ATTRIBUTION.search(" ".join(lowered.split())):
        problems.append("Narration never attributes the report to its sources.")
    if re.search(r"(?:https?://|www\.)|\b(?:[a-z0-9-]+\.)+(?:com|org|net|in|co|gov|edu)\b", spoken, re.I):
        problems.append("Narration contains a website URL or domain.")
    invented = sorted({row["quantity"] for row in quantity_evidence(script, story)
                       if not row["source_indices"]})
    if invented:
        problems.append("Script contains numbers or units that are not in the sources: " + ", ".join(invented[:6]))
    if SENSATIONAL.search(everything):
        problems.append("Script uses sensational wording.")
    # Reject the formulaic fallback language that makes a bulletin sound like
    # a generic template rather than a newsroom-written report.
    filler_patterns = (
        r"reports the same development",
        r"this is a developing report based on",
        r"more details are expected as",
        r"follow .{0,80} for clear, sourced updates",
        r"here is what you need to know",
        r"stay tuned for more",
    )
    if any(re.search(pattern, spoken, re.I) for pattern in filler_patterns):
        problems.append("Narration contains generic template filler; write a story-specific newsroom close.")
    if not 4 <= len(scenes) <= 5:
        problems.append("A broadcast news Short must contain 4-5 purposeful scenes.")
    if not 55 <= len(spoken.split()) <= 120:
        problems.append("News narration must contain 55-120 words without padding.")
    sensitive = is_sensitive(everything, ignore=publishers)
    if sensitive:
        problems.append(f"Script touches a sensitive subject ('{sensitive}') that needs a human editor.")
    return problems


def _publisher_mentioned(name: str, text: str) -> bool:
    """True when the publisher's name (or its distinctive first word) is spoken."""
    name_l, text_l = name.lower().strip(), text.lower()
    if name_l and name_l in text_l:
        return True
    head = re.sub(r"^the\s+", "", name_l).split(" ")[0]
    return len(head) >= 3 and re.search(rf"(?<![a-z]){re.escape(head)}(?![a-z])", text_l) is not None


def _concise_evidence_sentence(value: str, max_words: int = 16) -> str:
    """Keep fallback narration short without inventing or paraphrasing source facts."""
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    for part in re.split(r"(?<=[.!?])\s+", value):
        if part and len(part.split()) <= max_words and not part.endswith(("…", "...")):
            return part
    return ""


def template_script(story: dict) -> dict:
    """Model-free English script grounded in source excerpts, with no spoken website credits."""
    sources = story["sources"]
    if not sources:
        raise NoPublishableStory("Template fallback has no corroborating sources.")
    headline = _concise_evidence_sentence(story.get("headline", ""), max_words=20).rstrip(".")
    if not headline:
        raise NoPublishableStory("Template fallback has no complete headline within the narration budget.")
    detail = ""
    for source in sources:
        candidate = _concise_evidence_sentence(source.get("text_snippet", ""), 26)
        if candidate and candidate.rstrip(".").casefold() != headline.casefold():
            detail = candidate.rstrip(".") + "."
            break
    scenes = [
        {"say": f"According to corroborating reports, {headline}.",
         "label": "The lead",
         "image": "A restrained editorial visual directly illustrating the subject described in the verified headline",
         "keywords": ["editorial B-roll", "verified news subject"]},
        {"say": (f"One report adds this detail. {detail}" if detail else
                 "The headline is corroborated. The surrounding details still need separate confirmation."),
         "label": "The details",
         "image": "A close, factual illustrative visual related to the specific detail in the report",
         "keywords": ["news detail", "relevant subject B-roll"]},
        {"say": "A separate report independently corroborates the central development.",
         "label": "Corroboration",
         "image": "A second editorial visual showing the subject from a different factual angle",
         "keywords": ["independent reporting", "subject context"]},
        {"say": "The available reporting does not establish further details. We will not speculate.",
         "label": "What is known",
         "image": "A clean editorial graphic separating confirmed facts from unanswered questions",
         "keywords": ["verified facts", "editorial graphic"]},
        {"say": "That is what the available reporting establishes. Follow for verified updates.",
         "label": "The close",
         "image": "A minimal, professional newsroom closing shot without logos or fabricated event footage",
         "keywords": ["news bulletin close", "newsroom"]},
    ]
    # A short headline can leave the bulletin below the narration floor.
    # Prefer a distinct secondary report over padding or clipped sentences.
    second = next((line for row in sources[1:]
                   if (line := _concise_evidence_sentence(row.get("title", ""), 22))
                   and line.rstrip(".").casefold() != headline.casefold()), "")
    if second:
        scenes[2]["say"] = "A separate report puts it this way. " + second.rstrip(".") + "."
    for scene in scenes:
        scene["caption"] = scene["say"]
    if len(sources) >= 2 and second and detail:
        # Use the credited reports directly, without implying that stock
        # footage depicts the event. Sort the chronology by publication date.
        first, other = sources[0], next(row for row in sources[1:] if
            _concise_evidence_sentence(row.get("title", ""), 22) == second)
        for scene, text, report in zip(scenes, (headline, detail, second), (first, source, other)):
            scene.update(visual_type="evidence", title=scene["label"], on_screen_text=text,
                         source_label=report.get("publisher", ""), image=text)
        for scene, layout, transition, sound in zip(
                scenes, ("lead", "detail", "report", "", "credits"),
                ("", "wipe", "whip_pan", "lens_blur", "dissolve"),
                ("", "paper", "fast tracker", "tick", "deep hush")):
            scene.update(bulletin_layout=layout, transition=transition, sfx=sound)
        reports = sorted((first, other), key=lambda item: item.get("published") or "")
        if all(row.get("published") for row in reports):
            events = [{"date": row["published"][:10], "label": row.get("publisher", "")}
                      for row in reports]
            scenes[3].update(visual_type="timeline", title="Reporting timeline", timeline_events=events)
        publishers = " • ".join(row.get("publisher", "") for row in reports)
        scenes[4].update(visual_type="evidence", title="Source notes",
                         image=f"Source notes listing the two reporting outlets {publishers}",
                         on_screen_text=publishers,
                         source_label="Links in description")
    return {"title": headline, "hook": headline, "category": "news", "scenes": scenes}

def _build_news_description(title: str, sources: list[dict]) -> str:
    """Build a YouTube description with all used sources listed at the very end."""
    source_lines = []
    seen_source_urls = set()
    for source in sources:
        source_url = str(source.get("url") or "").strip()
        if not source_url or source_url in seen_source_urls:
            continue
        seen_source_urls.add(source_url)
        publisher = str(source.get("publisher") or "Publisher").strip()
        source_title = str(source.get("title") or "Source report").strip()
        source_lines.append(f"- {publisher} — {source_title}\n  {source_url}")
    sources_section = ("\n\nSources & Further Reading\n" + "\n".join(source_lines)
                       if source_lines else
                       "\n\nSources & Further Reading\nSource links were not available in the collected report metadata.")
    base_description = (
        f"{title}\n\n"
        "A sourced news summary. Visuals are illustrative and do not show the actual event.")
    return base_description + sources_section


def build_script(story: dict, language: str = "hinglish", *,
                 history: list[dict] | None = None) -> dict:
    """Write and validate the script; fails closed when it cannot be grounded."""
    language = str(language).strip().lower()
    if language not in _LANGUAGE_RULES:
        raise ValueError("Unsupported news language. Choose english, hindi or hinglish.")
    attempts = min(5, max(1, int(os.getenv("NEWS_SCRIPT_ATTEMPTS", "2") or 2)))
    prompt = NEWS_PROMPT.format(channel=cfg.CHANNEL_NAME, language_rule=_LANGUAGE_RULES[language],
                                first_publisher=story["sources"][0]["publisher"],
                                evidence=_evidence_text(story))
    request, last = prompt, "no attempt made"
    script = None
    events = []
    try:
        from core.script_engine import _ask_gemini, _parse, _repair_shorts_scene_language
        from core.content_qa import shorts_language_diagnostics
        best_draft, best_remaining = None, None
        for attempt in range(attempts):
            if attempt:
                events.append({"stage": "script", "strategy": f"redraft_{attempt}",
                               "defect": "invalid previous draft", "outcome": "failed"})
            try:
                candidate = _parse(_ask_gemini(request, model_offset=attempt) if attempt else _ask_gemini(request))
            except ValueError:
                last = "invalid JSON"
                request = prompt + "\n\nYour previous answer was not valid JSON. Return ONLY the JSON object."
                continue
            except Exception as exc:
                # A provider outage must not discard an earlier repairable draft.
                last = type(exc).__name__
                break
            problems = validate_news_script(candidate, story, language)
            if not problems:
                if attempt:
                    events[-1]["outcome"] = "repaired"
                script = candidate
                break
            diagnostics = shorts_language_diagnostics(candidate, language)
            remaining = len(diagnostics["invalid_scenes"])
            if remaining and (best_remaining is None or remaining <= best_remaining):
                best_draft, best_remaining = candidate, remaining
            last = "; ".join(problems)
            print(f"News script rejected: {last}")
            request = (prompt + "\n\nYour previous answer was rejected: " + last
                       + ". Fix every problem using ONLY the sources and return ONLY the corrected JSON.")
        if script is None and best_draft is not None:
            repaired = _repair_shorts_scene_language(
                best_draft, language, story["headline"], "news",
                audit=events, budget=(4 if language == "english" else 5) - len(events))
            if repaired is not None:
                candidate, _ = repaired
                # Language repair is not a grounding exemption: validate again against the original sources.
                problems = validate_news_script(candidate, story, language)
                if not problems:
                    script = candidate
                else:
                    last = "; ".join(problems)
    except Exception as exc:  # no model configured / every provider down
        last = type(exc).__name__
    for event in events:
        if event["outcome"] == "pending_validation":
            event["outcome"] = "repaired" if script is not None and event is events[-1] else "failed"
    if history is not None:
        history.extend(events)
    if script is None:
        # The fallback has English narration only. A provider failure cannot
        # authorize changing the requested language after targeted repair.
        if language != "english":
            raise NoPublishableStory(
                f"No grounded news script could be written in {language} ({last}). "
                "English template fallback cannot satisfy this language request."
            )
        # Explicit false disables it, while an unset/blank setting enables safe recovery.
        fallback_setting = os.getenv("NEWS_TEMPLATE_FALLBACK")
        fallback_enabled = fallback_setting is None or fallback_setting.strip().lower() not in {"0", "false", "no", "off"}
        if fallback_enabled:
            fallback = {"stage": "script", "strategy": "grounded_english_template",
                        "defect": "no valid English draft", "outcome": "failed"}
            if history is not None:
                history.append(fallback)
            script = template_script(story)
            problems = validate_news_script(script, story, language)
            if problems:
                raise NoPublishableStory("Template script failed grounding checks: " + "; ".join(problems))
            fallback["outcome"] = "repaired"
            print("News script: using the model-free attributed template.")
        else:
            raise NoPublishableStory(f"No grounded news script could be written ({last}).")
    script["format"] = KIND
    script["category"] = "news"
    script["language"] = language
    script["sources"] = [{"title": s.get("title") or "Source report",
                          "publisher": s.get("publisher") or "Publisher",
                          "url": _article_link(s),
                          "published": s.get("published"), "tier": s.get("tier")}
                         for s in story["sources"]]
    script["description"] = _build_news_description(
        script.get("title", story["headline"]), script["sources"])
    return script


# --- orchestration ----------------------------------------------------------

def run(language: str | None = None, upload: bool = False, candidates: list[dict] | None = None,
        output_dir: Path | None = None) -> dict:
    """Produce at most one news Short. Returns a JSON-safe result describing what happened."""
    from core.daily_news_pipeline import collect_candidates, load_seen, mark_seen, save_json
    from core.db import save_video
    from core.pipeline import build_shorts

    language = str(language or os.getenv("NEWS_LANGUAGE", "hinglish")).strip().lower()
    output_dir = Path(output_dir or cfg.OUTPUT_DIR / "daily_news")
    state_dir = cfg.STATE_DIR / "daily_news"
    feed_errors = []
    trend_report = {"available": False, "reason": "candidates supplied externally"}
    if candidates is None:
        collected = collect_candidates()
        candidates, feed_errors = collected["candidates"], collected.get("feed_errors", [])
        trend_report = collected.get("youtube_trending", trend_report)
    seen = load_seen(state_dir / "seen.json")
    fresh = [item for item in candidates if item.get("id") not in seen]
    ledger = dedupe.Ledger()
    region_path = _region_history_path(state_dir)
    region_history = _read_region_history(region_path)
    target_region = _target_region(region_history)
    story, audit = select_story(fresh, ledger, target_region=target_region)
    reason_counts = {}
    for item in audit:
        reason = str(item.get("reason") or "not eligible")
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    selection = {
        "generated_at": _now().isoformat(), "candidate_count": len(fresh),
        "editorial_mix_target": {"india_percent": 50, "world_percent": 50,
                                 "target_for_this_run": target_region,
                                 "rolling_history_count": len(region_history)},
        "clusters_considered_count": len(audit), "feed_errors": feed_errors,
        "youtube_trending": trend_report,
        "eligible_cluster_count": sum(1 for item in audit if item.get("eligible")),
        "rejection_reason_counts": reason_counts,
        "clusters_considered": audit,
        "manual_review_queue": [item for item in audit if not item.get("eligible")],
        "selected": story and {"headline": story["headline"], "reason": story["reason"],
                               "region": story["region"], "youtube_trend_score": story["youtube_trend_score"],
                               "sources": story["sources"]},
        "video_created": False if not story else None,
        "upload_attempted": False,
    }
    save_json(output_dir / "auto_selection.json", selection)
    if not story:
        save_json(output_dir / "manual_review_queue.json", {
            "status": "awaiting_human_source_review",
            "generated_at": selection["generated_at"],
            "candidate_count": len(fresh),
            "clusters": selection["manual_review_queue"],
            "note": ("This queue is for editorial investigation only. Rejected items are not "
                     "verified facts and must not be scripted or published without source review."),
        })
    if not story:
        return {"status": "no_story", "candidate_count": len(fresh),
                "reason": "No story was corroborated by eligible independent sources and safe to automate."}

    history: list[dict] = []
    try:
        script = build_script(story, language, history=history)
    except Exception:
        if history:
            from tempfile import mkdtemp
            attempt_dir = Path(mkdtemp(prefix="script-attempt-", dir=output_dir))
            save_json(attempt_dir / "repair_history.json", history)
        raise
    language = script.get("language", language)
    job_id = save_video(script["title"], KIND, language, "news", script, pipeline="daily_news_auto",
                        topic_key=dedupe.topic_key(story["headline"]),
                        source_ref=",".join(story["source_refs"][:20]))
    build_dir = cfg.BUILD_DIR / f"job_{job_id}"
    try:
        build_dir.mkdir(parents=True, exist_ok=True)
        if history:
            history_path = build_dir / "repair_history.json"
            if history_path.exists():
                raise RuntimeError("Existing repair history for a new news job. Check the build directory.")
            save_json(history_path, history)
        from core.jobs import Checkpoint, stable_hash
        checkpoint = Checkpoint(job_id, build_dir, content_type=KIND)
        save_json(build_dir / "news_selection.json", story)
        save_json(build_dir / "verification.json", {
            "status": "PASS", "method": "deterministic source-tier and independence gate",
            "quantity_evidence": quantity_evidence(script, story),
            "gate": story["gate"], "sources": story["sources"], "checked_at": _now().isoformat(),
            "notice": "Automated source-tier corroboration only; the dedicated private-release gate independently checks script, render QA, MP4 geometry/duration, channel identity, and YouTube privacy read-back.",
        })
        refs = ",".join(story["source_refs"][:20])
        identity = stable_hash(job_id, KIND, dedupe.topic_key(story["headline"]), refs)
        checkpoint.mark("research", "done", input_hash=identity,
                        files=["news_selection.json", "verification.json"])
        checkpoint.mark("script", "done", input_hash=stable_hash(identity, language, story),
                        result=script)
    except BaseException as exc:
        try:
            from core.db import update_video
            update_video(job_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:1000])
        except Exception:
            pass
        try:
            from core.recovery import write_failure_report
            write_failure_report(job_id, exc, build_dir=build_dir, pipeline="daily_news_auto")
        except Exception:
            pass
        raise
    video = build_shorts(script, job_id, language=language)
    _record_region(region_path, story["region"], story["headline"])
    # Record immediately so a later failure cannot cause the same story to be rebuilt.
    ledger.record(KIND, script["title"], topic=story["headline"], source_refs=story["source_refs"],
                  job_id=job_id, status="built")
    mark_seen(story["source_refs"], state_dir)
    result = {"status": "built", "job_id": job_id, "video": str(video), "title": script["title"],
              "sources": [s["publisher"] for s in story["sources"]]}
    if upload:
        from core.publish import DuplicateUpload
        from core.release_gate import ReleaseBlocked
        from core.news_private_release import NewsAutoReleaseBlocked, publish_news_job
        try:
            result["upload"] = publish_news_job(job_id, wait=True)
            result["status"] = "uploaded"
        except (ReleaseBlocked, DuplicateUpload, NewsAutoReleaseBlocked) as exc:
            # The video exists and is kept for review; it is simply not uploaded.
            # A failed automated gate leaves the MP4 available for investigation; it is never force-uploaded.
            result["status"] = "upload_blocked"
            result["upload_blocked_reason"] = str(exc)
            try:
                from core.db import get_video
                from core.local_review import build_package
                result["review_package"] = build_package(get_video(job_id)).get("package_dir")
            except Exception as review_exc:      # the package is a convenience here, never a failure
                result["review_package_error"] = str(review_exc)[:300]
    return result
