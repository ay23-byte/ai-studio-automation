"""Deterministic Stage 2 editorial checks for evidence-led documentaries."""
from __future__ import annotations
import re
from collections import Counter

_REQUIRED = {"context", "case_study", "mechanism", "consequences"}
_ALIASES = {"origins":"context", "background":"context", "named_case_study":"case_study",
            "case":"case_study", "how_it_works":"mechanism", "expert":"expert_perspective",
            "expert_perspectives":"expert_perspective", "impact":"consequences",
            "ending":"outro", "conclusion":"outro"}
_ALLOWED = {"fact", "estimate", "allegation", "analysis"}

def _words(value):
    return re.findall(r"[^\W_]+(?:['’][^\W_]+)?", str(value or "").casefold(), flags=re.UNICODE)

def _sentences(value):
    return [re.sub(r"\s+", " ", item).strip().casefold()
            for item in re.split(r"(?<=[.!?।])\s+", str(value or "")) if len(_words(item)) >= 8]

def validate_documentary_script(script, *, duration_min=18, duration_max=30):
    """Validate chapter architecture, source-linked claims and repeated narration."""
    if not isinstance(script, dict):
        raise ValueError("Documentary editorial input must be a JSON object.")
    sections = script.get("sections")
    if not isinstance(sections, list) or len(sections) < 5:
        raise ValueError("Documentary needs at least five sections, including a cold open and resolved outro.")
    types, sizes, refs, sentences = [], [], [], []
    for index, section in enumerate(sections, 1):
        if not isinstance(section, dict):
            raise ValueError(f"Section {index} must be an object.")
        title = str(section.get("title") or "").strip()
        narration = str(section.get("narration") or "").strip()
        if not title or len(title) > 100:
            raise ValueError(f"Section {index} needs a concise title (1–100 characters).")
        count = len(_words(narration))
        if count < 45:
            raise ValueError(f"Section {index} ({title}) is too short to carry a meaningful chapter.")
        kind = str(section.get("section_type") or "").strip().lower()
        types.append(_ALIASES.get(kind, kind))
        sizes.append(count)
        claim_refs = section.get("claim_refs")
        if not isinstance(claim_refs, list):
            raise ValueError(f"Section {index} must include claim_refs for its material factual narration.")
        refs.extend(str(item).strip() for item in claim_refs if str(item).strip())
        sentences.extend(_sentences(narration))
    if types[0] != "cold_open":
        raise ValueError("The first documentary section must be a cold_open.")
    if types[-1] != "outro":
        raise ValueError("The final documentary section must be an outro that resolves the opening question.")
    missing = sorted(_REQUIRED - set(types))
    if missing:
        raise ValueError("Documentary chapter arc is incomplete; missing section types: " + ", ".join(missing) + ".")
    if len(set(types)) < 5:
        raise ValueError("Documentary needs at least five distinct editorial section types.")
    total = sum(sizes)
    largest = max(sizes) / max(1, total)
    if largest > 0.38:
        raise ValueError(f"Chapter balance is too uneven: one section contains {largest:.0%} of narration (maximum 38%).")
    sources = script.get("sources") if isinstance(script.get("sources"), list) else []
    source_ids = {str(item.get("source_id") or item.get("id") or "").strip()
                  for item in sources if isinstance(item, dict)}
    source_ids.discard("")
    claims = script.get("claims")
    if not isinstance(claims, list) or len(claims) < 15:
        raise ValueError("Documentary needs at least 15 structured, checkable claims.")
    claim_map = {}
    for index, claim in enumerate(claims, 1):
        if not isinstance(claim, dict):
            raise ValueError(f"Claim {index} must be an object.")
        cid = str(claim.get("claim_id") or "").strip()
        text = str(claim.get("text") or "").strip()
        evidence = str(claim.get("evidence") or "").strip()
        kind = str(claim.get("claim_type") or "").strip().lower()
        claim_sources = claim.get("source_ids")
        if not cid or cid in claim_map:
            raise ValueError(f"Claim {index} has a missing or duplicate claim_id.")
        if not text or not evidence or kind not in _ALLOWED:
            raise ValueError(f"Claim {cid} needs text, an evidence note and a valid claim_type.")
        if not isinstance(claim_sources, list):
            raise ValueError(f"Claim {cid} source_ids must be a list.")
        unknown = [str(item) for item in claim_sources if str(item) not in source_ids]
        if unknown:
            raise ValueError(f"Claim {cid} references unknown source IDs: {', '.join(unknown)}.")
        if kind in {"fact", "estimate", "allegation"} and not claim_sources:
            raise ValueError(f"Material {kind} claim {cid} has no source IDs.")
        claim_map[cid] = claim
    unknown_refs = sorted(set(refs) - set(claim_map))
    if unknown_refs:
        raise ValueError("Sections reference unknown claim IDs: " + ", ".join(unknown_refs) + ".")
    unused = sorted(set(claim_map) - set(refs))
    if unused:
        raise ValueError("Claims are not mapped to narration via claim_refs: " + ", ".join(unused[:12]) + ".")
    counts = Counter(sentences)
    repeated = sum(len(_words(sentence)) * (count - 1) for sentence, count in counts.items() if count > 1)
    repetition = repeated / max(1, sum(len(_words(sentence)) for sentence in sentences))
    if repetition > 0.12:
        raise ValueError(f"Documentary repeats too much narration ({repetition:.1%}; maximum 12%).")
    report = {
        "status":"PASS", "stage":"editorial_script",
        "target_runtime_minutes":{"minimum":float(duration_min),"maximum":float(duration_max)},
        "section_count":len(sections), "section_types":types, "narration_words":total,
        "largest_section_share":round(largest,4), "claim_count":len(claim_map),
        "claim_refs_in_sections":len(set(refs)), "claim_coverage":round(len(set(refs))/max(1,len(claim_map)),4),
        "repeated_sentence_word_ratio":round(repetition,4), "human_editorial_review_required":True,
        "limitations":[
            "Structure and lexical checks do not prove factual truth or source authority.",
            "Claim references are traceability metadata, not semantic proof that every spoken clause is supported.",
            "Human review remains required for interpretation, causality, contested claims and storytelling quality."
        ]
    }
    script["editorial_validation"] = report
    return report
