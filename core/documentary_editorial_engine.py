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

# One source of truth for the chapter-arc floor: a cold_open, one chapter per
# required type, and a resolving outro. `core.script_engine` pre-checks the same
# number before expensive rendering, so the two gates cannot drift apart.
MINIMUM_SECTIONS = 1 + len(_REQUIRED) + 1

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
    # The arithmetic minimum is six, not five: a cold_open, the four required
    # types and a closing outro. A five-section draft was already rejected two
    # ways below, but by the "chapter arc is incomplete; missing section types:
    # X" message, so this branch could never explain the real failure
    # (audit 01: the CI annotation "sections=5" sent readers looking for a
    # missing count check rather than a missing chapter type).
    if not isinstance(sections, list) or len(sections) < MINIMUM_SECTIONS:
        raise ValueError(
            "Documentary needs at least "
            + str(MINIMUM_SECTIONS)
            + " sections: a cold_open, one each of "
            + ", ".join(sorted(_REQUIRED))
            + ", and a resolving outro.")
    types, sizes, sentences = [], [], []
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
    claims = script.get("claims")
    if not isinstance(claims, list) or len(claims) < 15:
        raise ValueError("Documentary needs at least 15 structured, checkable claims.")
    # One deterministic pass reports every claim, source and narration problem at once,
    # instead of failing on the first orphan or stale reference.
    from core.claim_integrity import ClaimIntegrityError, analyze_claim_integrity, format_report
    integrity = analyze_claim_integrity(script)
    if not integrity["passed"]:
        raise ClaimIntegrityError(format_report(integrity), integrity)
    claim_map = {row["claim_id"]: row for row in integrity["claims"]}
    refs = {ref for row in integrity["sections"] for ref in row["claim_refs"]}
    counts = Counter(sentences)
    repeated = sum(len(_words(sentence)) * (count - 1) for sentence, count in counts.items() if count > 1)
    repetition = repeated / max(1, sum(len(_words(sentence)) for sentence in sentences))
    if repetition > 0.12:
        raise ValueError(f"Documentary repeats too much narration ({repetition:.1%}; maximum 12%).")
    summary = integrity["summary"]
    report = {
        "status":"PASS", "stage":"editorial_script",
        "target_runtime_minutes":{"minimum":float(duration_min),"maximum":float(duration_max)},
        "section_count":len(sections), "section_types":types, "narration_words":total,
        "largest_section_share":round(largest,4), "claim_count":len(claim_map),
        "claim_refs_in_sections":len(refs), "claim_coverage":round(len(refs)/max(1,len(claim_map)),4),
        "repeated_sentence_word_ratio":round(repetition,4), "human_editorial_review_required":True,
        "claim_integrity": {
            "schema_version": integrity["schema_version"],
            "error_count": integrity["error_count"], "warning_count": integrity["warning_count"],
            "unspoken_claim_ids": summary["unspoken_claim_ids"],
            "machine_repaired_claim_count": summary["machine_repaired_claim_count"],
            "source_count": summary["source_count"],
            "warnings": [issue["message"] for issue in integrity["issues"]
                         if issue["severity"] == "warning"][:40],
        },
        "limitations":[
            "Structure and lexical checks do not prove factual truth or source authority.",
            "Claim references are traceability metadata, not semantic proof that every spoken clause is supported.",
            "Unspoken and machine-repaired claims need an explicit human decision before release.",
            "Human review remains required for interpretation, causality, contested claims and storytelling quality."
        ]
    }
    script["editorial_validation"] = report
    return report
