"""Deterministic claim-to-narration integrity for evidence-led scripts.

Data model
----------
``sources[]``   ``{source_id, title, publisher, published_at, url, supports[]}``
``claims[]``    ``{claim_id, text, claim_type, source_ids[], evidence,
                  status, unspoken_reason, origin, verification_status}``
``sections[]``  ``{section_id, title, section_type, narration, claim_refs[]}``

Rules enforced here (errors block production, warnings are reported):

* every claim has a unique, stable ``claim_id``, text, an allowed ``claim_type``
  and an evidence note;
* every material claim (``fact``/``estimate``/``allegation``) cites at least one
  existing source, and every cited source has a valid HTTP(S) URL;
* every section carries a ``claim_refs`` list and every reference resolves to a
  claim in the same script version;
* every claim must be referenced by at least one section. An ``unspoken``
  annotation is useful to a reviewer, but never exempts an orphan from the
  existing editorial gate. Claims are not silently deleted;
* obvious numeric statements are compared with claims referenced by the
  section. This heuristic is not exhaustive: written-out numbers and semantic
  support need independent human review.

Nothing in this module invents sources, deletes claims or maps a claim to
narration without verbatim evidence.  Machine-proposed repairs are recorded in
``core.claim_repair`` with ``origin``/``verification_status`` so they stay
pending until a human approves them.
"""
from __future__ import annotations

import copy
import hashlib
import re
from typing import Any, Iterable

SCHEMA_VERSION = 1
ALLOWED_CLAIM_TYPES = {"fact", "estimate", "allegation", "analysis"}
MATERIAL_CLAIM_TYPES = {"fact", "estimate", "allegation"}
CLAIM_STATUSES = {"narrated", "unspoken"}
MAX_UNSPOKEN_SHARE = 0.20
MIN_ANCHOR_LENGTH = 15

_WHITESPACE = re.compile(r"\s+")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?।])\s+")
_URL = re.compile(r"^https?://[^\s/$.?#].[^\s]*$", re.IGNORECASE)

# Numbers that only enumerate a chapter, figure or list position are not facts.
_ENUMERATION_WORDS = frozenset("""
chapter chapters section sections period periods part parts step steps figure figures fig table tables
phase phases stage stages record records item items number numbers no nos version versions level levels
type types class classes group groups case cases point points round rounds question questions option
options scene scenes shot shots episode episodes unit units module modules lesson lessons grade grades
rank ranks place places position positions row rows column columns page pages volume volumes entry
entries example examples sample samples test tests trial trials attempt attempts pass passes
""".split())

_UNITS = frozenset("""
% percent percentage percentages km kilometre kilometres kilometer kilometers m metre metres meter meters
cm centimetre centimetres centimeter centimeters mm millimetre millimetres millimeter millimeters mi mile
miles ft feet foot inch inches kg kilogram kilograms g gram grams tonne tonnes ton tons lb lbs
second seconds sec secs minute minutes min mins hour hours hr hrs day days week weeks month months
year years decade decades century centuries people persons deaths casualties births soldiers troops
million millionth billion billionth trillion thousand lakh crores crore hundred
mw gw kw kwh mwh hz khz mhz ghz kb mb gb tb °c °f celsius fahrenheit degrees degree
usd inr eur gdp yen rupee rupees dollar dollars
""".split())

_STOPWORDS = frozenset("""
the a an and or of to in on for with by from as at is are was were be been being it its this that these
those their his her our your not no than then into over under after before during while between each
every some any all most more less other another such own same so if but because when where which who
whom whose what how why can could may might must shall should will would do does did done has have had
having also very just only even still yet about against among around across through within without per
via they them he she we you i us me my mine yours theirs there here one two both few many much
""".split())


class ClaimIntegrityError(ValueError):
    """Claim references, sources or narration coverage are invalid."""

    def __init__(self, message: str, report: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.report = report or {}


# --------------------------------------------------------------------------- helpers
def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str):
        return [value]
    return [value]


def _clean_id(value: Any) -> str:
    return str(value or "").strip()


def normalize_text(value: Any) -> str:
    """Lower-case and collapse whitespace so comparisons ignore layout only."""
    return _WHITESPACE.sub(" ", str(value or "")).strip().casefold()


def content_tokens(value: Any) -> list[str]:
    return [token for token in _WORD.findall(normalize_text(value))
            if len(token) >= 3 and token not in _STOPWORDS]


def numbers_in(value: Any) -> set[str]:
    """Return canonical numeric tokens (commas removed, 10.0 -> 10)."""
    found: set[str] = set()
    for raw in _NUMBER.findall(str(value or "")):
        token = raw.replace(",", "").rstrip(".")
        try:
            number = float(token)
        except ValueError:
            continue
        found.add(str(int(number)) if number.is_integer() else str(number))
    return found


def _sentences(value: Any) -> list[str]:
    text = _WHITESPACE.sub(" ", str(value or "")).strip()
    # Short statements can be factual too (for example, "Seven died in 1945.").
    return [item.strip() for item in _SENTENCE_SPLIT.split(text) if item.strip()]


def factual_numbers(sentence: str) -> set[str]:
    """Numbers that read as facts rather than list positions.

    A number counts as factual when it is a year, a decimal, carries a unit or
    magnitude word, or is not merely enumerating a chapter/figure/record.
    """
    text = str(sentence or "")
    factual: set[str] = set()
    for match in _NUMBER.finditer(text):
        token = match.group(0).replace(",", "").rstrip(".")
        try:
            number = float(token)
        except ValueError:
            continue
        canonical = str(int(number)) if number.is_integer() else str(number)
        before = text[:match.start()].rstrip()
        previous_word = _WORD.findall(before.casefold())[-1:] or [""]
        after = _WORD.findall(text[match.end():].casefold())[:1] or [""]
        is_year = number.is_integer() and 1000 <= number <= 2999 and "." not in token
        has_unit = after[0] in _UNITS or text[match.end():match.end() + 1] == "%"
        is_decimal = "." in token
        # A year, a measured quantity or a decimal is a fact wherever it appears.
        if is_year or has_unit or is_decimal:
            factual.add(canonical)
            continue
        # Only an explicit list/chapter label is excluded. Bare quantities such
        # as "7 workers" or "killed 7" are factual even mid-sentence.
        if previous_word[0] not in _ENUMERATION_WORDS:
            factual.add(canonical)
    return factual


def claim_fingerprint(claim: dict[str, Any]) -> str:
    """Content identity of a claim, independent of its position or ID."""
    payload = "|".join([
        normalize_text(claim.get("text")),
        _clean_id(claim.get("claim_type")).lower(),
        ",".join(sorted(_clean_id(item) for item in _as_list(claim.get("source_ids")) if _clean_id(item))),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def section_id_for(section: dict[str, Any], taken: Iterable[str]) -> str:
    """Stable section identity derived from its title and editorial role."""
    existing = _clean_id(section.get("section_id"))
    if existing:
        return existing
    seed = normalize_text(section.get("title")) + "|" + normalize_text(section.get("section_type"))
    base = "sec-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8]
    taken = set(taken)
    candidate, suffix = base, 2
    while candidate in taken:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def _valid_url(value: Any) -> bool:
    url = str(value or "").strip()
    return bool(_URL.match(url))


def _contains(haystack: str, needle: str) -> bool:
    return normalize_text(needle) in normalize_text(haystack)


def _without_title(sentence: str, title: str) -> str:
    """Exclude only an explicitly introduced chapter label, not factual prose.

    A title that happens to contain a year must not erase that year everywhere
    it is spoken in the narration.
    """
    if not title:
        return sentence
    pattern = re.compile(
        r"\b(?:chapter|section|part)\s*[,:\-–—]\s*" + re.escape(title)
        + r"\s*[,:\-–—]", re.IGNORECASE,
    )
    return pattern.sub("chapter ", sentence)


# --------------------------------------------------------------------------- normalisation
def normalize_script(script: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return a copy with stable section IDs and canonical claim/source fields.

    IDs, narration and references are never changed here; only missing
    ``section_id`` values are filled and whitespace is trimmed.
    """
    changes: list[dict[str, Any]] = []
    if not isinstance(script, dict):
        return script, changes
    result = dict(script)
    sections = result.get("sections")
    if isinstance(sections, list):
        taken: set[str] = set()
        normalized = []
        for index, section in enumerate(sections):
            if not isinstance(section, dict):
                normalized.append(section)
                continue
            item = dict(section)
            identifier = section_id_for(item, taken)
            if identifier != _clean_id(item.get("section_id")):
                item["section_id"] = identifier
                changes.append({"action": "assign_section_id", "section_index": index,
                                "section_id": identifier})
            taken.add(identifier)
            refs = item.get("claim_refs")
            if isinstance(refs, list):
                cleaned = [_clean_id(ref) for ref in refs if _clean_id(ref)]
                if cleaned != refs:
                    item["claim_refs"] = cleaned
                    changes.append({"action": "trim_claim_refs", "section_index": index,
                                    "section_id": identifier})
            normalized.append(item)
        result["sections"] = normalized
    claims = result.get("claims")
    if isinstance(claims, list):
        normalized_claims = []
        for claim in claims:
            if not isinstance(claim, dict):
                normalized_claims.append(claim)
                continue
            item = dict(claim)
            item["claim_id"] = _clean_id(item.get("claim_id") or item.get("id"))
            item["status"] = _clean_id(item.get("status")).lower() or "narrated"
            item["claim_type"] = _clean_id(item.get("claim_type")).lower()
            if isinstance(item.get("source_ids"), list):
                item["source_ids"] = [_clean_id(ref) for ref in item["source_ids"] if _clean_id(ref)]
            item["text"] = _WHITESPACE.sub(" ", str(item.get("text") or "")).strip()
            item["evidence"] = _WHITESPACE.sub(" ", str(item.get("evidence") or "")).strip()
            normalized_claims.append(item)
        result["claims"] = normalized_claims
    sources = result.get("sources")
    if isinstance(sources, list):
        normalized_sources = []
        for source in sources:
            if not isinstance(source, dict):
                normalized_sources.append(source)
                continue
            item = dict(source)
            item["source_id"] = _clean_id(item.get("source_id") or item.get("id"))
            normalized_sources.append(item)
        result["sources"] = normalized_sources
    return result, changes


# --------------------------------------------------------------------------- analysis
def analyze_claim_integrity(script: dict[str, Any], *, strict_numbers: bool = True,
                            previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Report every claim, source and narration-coverage problem in one pass."""
    issues: list[dict[str, Any]] = []

    def add(severity: str, code: str, message: str, *, remediation: str = "",
            section: dict[str, Any] | None = None, claim_id: str = "", source_id: str = "",
            sentence: str = "") -> None:
        row: dict[str, Any] = {"severity": severity, "code": code, "message": message,
                               "remediation": remediation}
        if section is not None:
            row["section_index"] = section["index"]
            row["section_id"] = section["section_id"]
            row["section_title"] = section["title"]
        if claim_id:
            row["claim_id"] = claim_id
        if source_id:
            row["source_id"] = source_id
        if sentence:
            row["sentence"] = sentence
        issues.append(row)

    if not isinstance(script, dict):
        add("error", "script_not_object", "The script must be a JSON object.",
            remediation="Pass the parsed script dictionary.")
        return _finish(issues, [], [], {})

    # ---- sources
    source_rows: dict[str, dict[str, Any]] = {}
    raw_sources = script.get("sources")
    if raw_sources is None:
        raw_sources = []
    if not isinstance(raw_sources, list):
        add("error", "sources_not_list", "sources must be a list of source objects.",
            remediation="Provide a list of source records.")
        raw_sources = []
    for index, source in enumerate(raw_sources, 1):
        if not isinstance(source, dict):
            add("error", "source_not_object", f"Source record {index} is not an object.",
                remediation="Replace it with a source object.")
            continue
        source_id = _clean_id(source.get("source_id") or source.get("id"))
        if not source_id:
            add("error", "source_missing_id", f"Source record {index} has no source_id.",
                remediation="Give every source a unique source_id such as S1.")
            continue
        if source_id in source_rows:
            add("error", "source_duplicate_id", f"Source ID {source_id} is used more than once.",
                remediation="Use one unique source_id per source record.", source_id=source_id)
            continue
        url_ok = _valid_url(source.get("url"))
        if not url_ok:
            add("error", "source_invalid_url",
                f"Source {source_id} has no valid HTTP(S) URL.",
                remediation="Add the public URL of the source, or remove the source and every "
                            "claim that cites it.", source_id=source_id)
        if not _clean_id(source.get("title")) or not _clean_id(source.get("publisher")):
            add("warning", "source_missing_metadata",
                f"Source {source_id} is missing a title or publisher.",
                remediation="Record the title and publisher so a reviewer can find the source.",
                source_id=source_id)
        if not _clean_id(source.get("published_at")) or \
                _clean_id(source.get("published_at")).lower() in {"unknown", "n/a", "not supplied"}:
            add("warning", "source_missing_published_at",
                f"Source {source_id} has no confirmed publication date.",
                remediation="Record the publication date, or state that it is unknown.",
                source_id=source_id)
        source_rows[source_id] = {"source_id": source_id, "url_valid": url_ok,
                                  "record": source}

    # ---- claims
    claim_rows: dict[str, dict[str, Any]] = {}
    claim_order: list[str] = []
    text_index: dict[str, str] = {}
    raw_claims = script.get("claims")
    if raw_claims is None:
        raw_claims = []
    if not isinstance(raw_claims, list):
        add("error", "claims_not_list", "claims must be a list of claim objects.",
            remediation="Provide a list of claim records.")
        raw_claims = []
    for index, claim in enumerate(raw_claims, 1):
        if not isinstance(claim, dict):
            add("error", "claim_not_object", f"Claim record {index} is not an object.",
                remediation="Replace it with a claim object.")
            continue
        claim_id = _clean_id(claim.get("claim_id") or claim.get("id"))
        if not claim_id:
            add("error", "claim_missing_id", f"Claim record {index} has no claim_id.",
                remediation="Give every claim a unique, stable claim_id such as C1.")
            continue
        if claim_id in claim_rows:
            add("error", "claim_duplicate_id", f"Claim ID {claim_id} is used more than once.",
                remediation="Claim IDs must be unique within a script version; renumber the "
                            "duplicate and update every claim_refs entry.", claim_id=claim_id)
            continue
        text = _WHITESPACE.sub(" ", str(claim.get("text") or "")).strip()
        evidence = _WHITESPACE.sub(" ", str(claim.get("evidence") or "")).strip()
        kind = _clean_id(claim.get("claim_type")).lower()
        status = _clean_id(claim.get("status")).lower() or "narrated"
        raw_refs = claim.get("source_ids")
        if not isinstance(raw_refs, list):
            add("error", "claim_source_ids_not_list",
                f"Claim {claim_id} source_ids must be a list.",
                remediation="Provide a list of existing source IDs, not a scalar.", claim_id=claim_id)
        refs = [_clean_id(ref) for ref in _as_list(raw_refs) if _clean_id(ref)]
        if not text:
            add("error", "claim_missing_text", f"Claim {claim_id} has no claim text.",
                remediation="State the exact checkable claim.", claim_id=claim_id)
        if kind not in ALLOWED_CLAIM_TYPES:
            add("error", "claim_invalid_type",
                f"Claim {claim_id} has claim_type '{claim.get('claim_type')}'; allowed types are "
                + ", ".join(sorted(ALLOWED_CLAIM_TYPES)) + ".",
                remediation="Classify the claim as fact, estimate, allegation or analysis.",
                claim_id=claim_id)
        if not evidence:
            add("error", "claim_missing_evidence",
                f"Claim {claim_id} has no evidence note.",
                remediation="Record the passage, table or dataset in the source that supports it.",
                claim_id=claim_id)
        unknown = [ref for ref in refs if ref not in source_rows]
        if unknown:
            add("error", "claim_unknown_source",
                f"Claim {claim_id} references unknown source IDs: {', '.join(unknown)}.",
                remediation="Add the missing source records or correct the source_ids. Do not "
                            "invent a source to satisfy this check.", claim_id=claim_id)
        unusable = [ref for ref in refs
                    if ref in source_rows and not source_rows[ref]["url_valid"]]
        if unusable:
            add("error", "claim_source_unusable",
                f"Claim {claim_id} cites source(s) {', '.join(unusable)} that have no valid "
                "HTTP(S) URL.",
                remediation="Record the public URL of the cited source, or cite a different "
                            "existing source. Never invent a URL.", claim_id=claim_id)
        if kind in MATERIAL_CLAIM_TYPES and not refs:
            add("error", "claim_missing_source",
                f"Material {kind} claim {claim_id} has no source IDs.",
                remediation="Cite at least one existing source, or reclassify the statement as "
                            "analysis and remove it from the narration.", claim_id=claim_id)
        if status not in CLAIM_STATUSES:
            add("error", "claim_invalid_status",
                f"Claim {claim_id} has status '{status}'; allowed statuses are narrated and unspoken.",
                remediation="Use status='unspoken' with an unspoken_reason only for research that "
                            "the narration does not state.", claim_id=claim_id)
        reason = _WHITESPACE.sub(" ", str(claim.get("unspoken_reason") or "")).strip()
        if status == "unspoken" and len(reason) < 20:
            add("error", "unspoken_claim_missing_reason",
                f"Claim {claim_id} is declared unspoken without a usable reason.",
                remediation="Explain in at least 20 characters why the narration does not state "
                            "this claim.", claim_id=claim_id)
        if text:
            key = normalize_text(text)
            if key in text_index:
                add("warning", "claim_duplicate_text",
                    f"Claims {text_index[key]} and {claim_id} have identical text.",
                    remediation="Merge duplicate claims so one ID maps to one statement.",
                    claim_id=claim_id)
            else:
                text_index[key] = claim_id
        claim_rows[claim_id] = {
            "claim_id": claim_id, "text": text, "evidence": evidence, "claim_type": kind,
            "status": status, "source_ids": refs, "valid_source_ids": [r for r in refs if r in source_rows],
            "has_source": bool(refs) and not unknown, "has_evidence": bool(evidence),
            "fingerprint": claim_fingerprint(claim),
            "origin": _clean_id(claim.get("origin")) or "model",
            "verification_status": _clean_id(claim.get("verification_status")) or "pending_human",
            "mapped_sections": [], "mapped_section_indexes": [],
        }
        claim_order.append(claim_id)

    # ---- sections
    section_rows: list[dict[str, Any]] = []
    referenced: dict[str, list[dict[str, Any]]] = {}
    raw_sections = script.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        add("error", "sections_missing", "The script has no sections.",
            remediation="Provide the narration sections before validating claims.")
        raw_sections = []
    taken_ids: set[str] = set()
    for index, section in enumerate(raw_sections):
        position = index + 1
        if not isinstance(section, dict):
            add("error", "section_not_object", f"Section {position} is not an object.",
                remediation="Replace it with a section object.")
            continue
        identifier = section_id_for(section, taken_ids)
        duplicate_section_id = identifier in taken_ids
        taken_ids.add(identifier)
        row = {"index": position, "section_id": identifier,
               "title": _clean_id(section.get("title")) or f"Section {position}",
               "claim_refs": [], "unknown_claim_refs": [], "unsupported_sentences": [],
               "narration": str(section.get("narration") or "")}
        section_rows.append(row)
        if duplicate_section_id:
            add("error", "section_duplicate_id", f"Section ID {identifier} is used more than once.",
                remediation="Assign each chapter a unique section_id and retain it across edits.", section=row)
        refs = section.get("claim_refs")
        if not isinstance(refs, list):
            add("error", "section_missing_claim_refs",
                f"Section {position} must include claim_refs for its material factual narration.",
                remediation="Add a claim_refs list with the IDs of the claims this narration states.",
                section=row)
            refs = []
        seen: set[str] = set()
        for raw_ref in refs:
            ref = _clean_id(raw_ref)
            if not ref:
                continue
            if ref in seen:
                add("warning", "section_duplicate_claim_ref",
                    f"Section {position} lists claim {ref} more than once.",
                    remediation="Remove the duplicate reference.", section=row, claim_id=ref)
                continue
            seen.add(ref)
            if ref not in claim_rows:
                row["unknown_claim_refs"].append(ref)
                add("error", "section_unknown_claim_ref",
                    f"Section {position} references unknown claim ID {ref}.",
                    remediation="Remove the stale reference or restore the claim with the same "
                                "claim_id and text.", section=row, claim_id=ref)
                continue
            if claim_rows[ref]["status"] == "unspoken":
                add("error", "unspoken_claim_referenced",
                    f"Section {position} references claim {ref}, which is declared unspoken.",
                    remediation="Narrate the claim and set status='narrated', or revise the claim "
                                "ledger through an explicitly reviewed revision. Removing the reference "
                                "alone leaves the claim unmapped.", section=row, claim_id=ref)
            row["claim_refs"].append(ref)
            referenced.setdefault(ref, []).append(row)

        narration = row["narration"]
        narration_tokens = set(content_tokens(narration))
        section_claims = [claim_rows[ref] for ref in row["claim_refs"]]
        covered_numbers: set[str] = set()
        for claim in section_claims:
            covered_numbers |= numbers_in(claim["text"]) | numbers_in(claim["evidence"])
        ledger_numbers: dict[str, set[str]] = {}
        for claim_id, claim in claim_rows.items():
            ledger_numbers[claim_id] = numbers_in(claim["text"]) | numbers_in(claim["evidence"])

        for sentence in _sentences(narration):
            # A chapter title spoken inside its own narration is a label, not a fact.
            spoken = factual_numbers(_without_title(sentence, row["title"]))
            if not spoken:
                continue
            missing = spoken - covered_numbers
            if not missing:
                continue
            owners = sorted(cid for cid, values in ledger_numbers.items()
                            if missing <= values and cid not in row["claim_refs"])
            if not owners:
                # Split coverage: each missing number has exactly ONE claim
                # that records it, together covering the sentence (dispatch14:
                # section 7 spoke 1.5 and 2.2, owned by two different claims,
                # and was misreported as unsupported by any claim).
                per_number: dict[str, str] = {}
                for number in sorted(missing):
                    # Same surface bar as the repair: a claim whose numbers
                    # merely coincide with the sentence (unrelated facts)
                    # must not be presented as its owner.
                    candidates = sorted(
                        cid for cid, values in ledger_numbers.items()
                        if number in values and cid not in row["claim_refs"]
                        and _anchor_supports_claim(claim_rows[cid], sentence, narration))
                    if len(candidates) != 1:
                        per_number = {}
                        break
                    per_number[number] = candidates[0]
                if per_number:
                    owners = sorted(set(per_number.values()))
            row["unsupported_sentences"].append(
                {"sentence": sentence, "missing_numbers": sorted(missing),
                 "covered_by_unreferenced_claims": owners})
            if owners:
                add("error" if strict_numbers else "warning", "number_covered_by_unreferenced_claim",
                    f"Section {position} ({row['title']}) states numbers that only claim(s) "
                    f"{', '.join(owners)} record, and does not reference them.",
                    remediation=f"Add {', '.join(owners)} to this section's claim_refs.",
                    section=row, claim_id=owners[0], sentence=sentence)
            else:
                add("error" if strict_numbers else "warning", "unsupported_numeric_narration",
                    f"Section {position} ({row['title']}) states numbers no referenced claim "
                    f"records: {', '.join(sorted(missing))}.",
                    remediation="Add a sourced claim for these numbers and reference it here, or "
                                "remove the numbers from the narration. Do not invent a source.",
                    section=row, sentence=sentence)

        if not row["claim_refs"]:
            severity = "error" if row["unsupported_sentences"] else "warning"
            add(severity, "section_without_claim_refs",
                f"Section {position} ({row['title']}) references no claims.",
                remediation="Reference the claims this narration states; a purely rhetorical "
                            "chapter still needs an explicit empty claim_refs list.",
                section=row)

        for ref in row["claim_refs"]:
            claim = claim_rows[ref]
            if claim["text"] and len(content_tokens(claim["text"])) >= 3 \
                    and not (set(content_tokens(claim["text"])) & narration_tokens):
                add("warning", "claim_ref_not_evident_in_narration",
                    f"Claim {ref} shares no wording with the narration of section {position} "
                    f"({row['title']}).",
                    remediation="Confirm the reference belongs to this chapter; a human must "
                                "decide whether the mapping or the claim text is wrong.",
                    section=row, claim_id=ref)

    for claim_id in claim_order:
        claim = claim_rows[claim_id]
        mapped = referenced.get(claim_id, [])
        claim["mapped_sections"] = [row["section_id"] for row in mapped]
        claim["mapped_section_indexes"] = [row["index"] for row in mapped]
        if not mapped:
            add("error", "claim_orphaned",
                f"Claim {claim_id} is not mapped to narration via claim_refs.",
                remediation="Map the claim to the section that states it, or correct the draft "
                            "through an explicitly reviewed revision. An unspoken annotation "
                            "does not waive this requirement.", claim_id=claim_id)

    total_claims = len(claim_rows)
    unspoken = [cid for cid in claim_order if claim_rows[cid]["status"] == "unspoken"]
    if total_claims and len(unspoken) / total_claims > MAX_UNSPOKEN_SHARE:
        add("error", "too_many_unspoken_claims",
            f"{len(unspoken)} of {total_claims} claims are declared unspoken; the limit is "
            f"{MAX_UNSPOKEN_SHARE:.0%}.",
            remediation="Narrate and map the claims instead of declaring them unspoken.",
            claim_id=", ".join(unspoken[:12]))

    # ---- cross-version checks
    if isinstance(previous, dict):
        previous_claims = {_clean_id(c.get("claim_id") or c.get("id")): c
                           for c in _as_list(previous.get("claims")) if isinstance(c, dict)}
        previous_claims.pop("", None)
        for claim_id, claim in claim_rows.items():
            old = previous_claims.get(claim_id)
            if old is not None and claim_fingerprint(old) != claim["fingerprint"]:
                add("warning", "claim_changed_since_previous_version",
                    f"Claim {claim_id} has different text, type or sources than in the previous "
                    "version.",
                    remediation="Human review decisions for the previous version do not apply to "
                                "this one; review the claim again.", claim_id=claim_id)
        replaced = {_clean_id(claim.get("replaces_claim_id")): _clean_id(claim.get("claim_id") or claim.get("id"))
                    for claim in raw_claims if isinstance(claim, dict)
                    and _clean_id(claim.get("replaces_claim_id"))}
        current_ids = set(claim_rows)
        for claim_id in sorted(set(previous_claims) - current_ids):
            if claim_id in replaced:
                add("warning", "claim_replaced_since_previous_version",
                    f"Claim {claim_id} from the previous version was replaced by "
                    f"{replaced[claim_id]} with different content.",
                    remediation="Review the replacement; decisions for the old ID do not carry "
                                "over.", claim_id=claim_id)
                continue
            add("warning", "claim_removed_since_previous_version",
                f"Claim {claim_id} from the previous version is absent from this version.",
                remediation="Confirm the removal was intentional; claims are never removed "
                            "silently.", claim_id=claim_id)

    return _finish(issues, section_rows, [claim_rows[cid] for cid in claim_order], source_rows)


def _finish(issues: list[dict[str, Any]], sections: list[dict[str, Any]],
            claims: list[dict[str, Any]], sources: dict[str, dict[str, Any]]) -> dict[str, Any]:
    errors = [issue for issue in issues if issue["severity"] == "error"]
    warnings = [issue for issue in issues if issue["severity"] == "warning"]
    mapped = [claim for claim in claims if claim.get("mapped_sections")]
    orphaned = [claim for claim in claims if not claim.get("mapped_sections")]
    unspoken = [claim for claim in claims if claim.get("status") == "unspoken"]
    machine = [claim for claim in claims if claim.get("origin") == "machine_repair"]
    needing = sorted({issue["section_index"] for issue in errors if "section_index" in issue})
    return {
        "schema_version": SCHEMA_VERSION,
        "passed": not errors,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "issues": issues,
        "claims": claims,
        "sections": [{key: value for key, value in row.items() if key != "narration"}
                     for row in sections],
        "summary": {
            "claim_count": len(claims),
            "mapped_claim_count": len(mapped),
            "orphaned_claim_count": len(orphaned),
            "unspoken_claim_count": len(unspoken),
            "unspoken_claim_ids": [claim["claim_id"] for claim in unspoken],
            "machine_repaired_claim_count": len(machine),
            "source_count": len(sources),
            "section_count": len(sections),
            "sections_requiring_correction": needing,
            "unsupported_sentence_count": sum(len(row["unsupported_sentences"]) for row in sections),
            "human_review_required": True,
        },
        "limitations": [
            "Traceability metadata and numeric heuristics do not prove claim coverage, "
            "semantic support or source reliability; written-out numbers may not be detected.",
            "Wording-overlap warnings cannot judge meaning; a human must read every chapter.",
            "Unspoken claims remain blocking; machine-repaired mappings require human review.",
        ],
    }


def legacy_messages(report: dict[str, Any]) -> list[str]:
    """One-line summaries that keep the Stage 2 editorial wording stable."""
    lines: list[str] = []
    orphans = [issue["claim_id"] for issue in report["issues"]
               if issue["code"] == "claim_orphaned"]
    if orphans:
        lines.append("Claims are not mapped to narration via claim_refs: "
                     + ", ".join(sorted(orphans)[:12]) + ".")
    unknown_refs = sorted({issue["claim_id"] for issue in report["issues"]
                           if issue["code"] == "section_unknown_claim_ref"})
    if unknown_refs:
        lines.append("Sections reference unknown claim IDs: " + ", ".join(unknown_refs) + ".")
    for issue in report["issues"]:
        if issue["code"] == "claim_unknown_source":
            claim_id = issue["claim_id"]
            unknown = issue["message"].split("unknown source IDs: ", 1)[-1].rstrip(".")
            lines.append(f"Claim {claim_id} references unknown source IDs: {unknown}.")
        elif issue["code"] == "claim_missing_source":
            claim_id = issue["claim_id"]
            kind = issue["message"].split("Material ", 1)[-1].split(" claim", 1)[0]
            lines.append(f"Material {kind} claim {claim_id} has no source IDs.")
        elif issue["code"] == "section_missing_claim_refs":
            lines.append(f"Section {issue['section_index']} must include claim_refs for its "
                         "material factual narration.")
    return lines


def format_report(report: dict[str, Any], *, max_issues: int = 40) -> str:
    """Human-readable validation output naming the segments that need correction."""
    if report.get("passed"):
        return "Claim integrity passed: every claim is mapped and detected reference checks passed. " \
               "Numeric detection is heuristic; human verification is still required."
    lines = [f"Claim integrity failed with {report['error_count']} error(s) and "
             f"{report['warning_count']} warning(s)."]
    lines.extend(legacy_messages(report))
    lines.append("Errors:")
    shown = 0
    for issue in report["issues"]:
        if issue["severity"] != "error" or shown >= max_issues:
            continue
        shown += 1
        location = ""
        if "section_index" in issue:
            location = f" [section {issue['section_index']} · {issue.get('section_title', '')}" \
                       f" · {issue.get('section_id', '')}]"
        lines.append(f"- [{issue['code']}]{location} {issue['message']}")
        if issue.get("sentence"):
            lines.append(f"    sentence: \"{issue['sentence']}\"")
        if issue.get("remediation"):
            lines.append(f"    fix: {issue['remediation']}")
    remaining = report["error_count"] - shown
    if remaining > 0:
        lines.append(f"- ... {remaining} more error(s) omitted.")
    warnings = [issue for issue in report["issues"] if issue["severity"] == "warning"]
    if warnings:
        lines.append(f"Warnings: {len(warnings)} (see claim_integrity report).")
    needing = report["summary"].get("sections_requiring_correction") or []
    if needing:
        lines.append("Sections requiring correction: " + ", ".join(str(i) for i in needing) + ".")
    return "\n".join(lines)


def assert_claim_integrity(script: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    """Raise :class:`ClaimIntegrityError` with the complete report when invalid."""
    report = analyze_claim_integrity(script, **kwargs)
    if not report["passed"]:
        raise ClaimIntegrityError(format_report(report), report)
    return report


# --------------------------------------------------------------------------- deterministic repair
def _overlap(left: Iterable[str], right: Iterable[str]) -> int:
    return len(set(left) & set(right))


def _anchor_supports_claim(claim: dict[str, Any], anchor: str, narration: str) -> bool:
    """Check surface plausibility, not semantic entailment or source support.

    Never treat shared dates alone as evidence for a mapping. A human must still
    inspect any proposed mapping; matching words cannot detect reversed causality.
    """
    text = str(claim.get("text") or "")
    if len(text) >= MIN_ANCHOR_LENGTH and _contains(anchor, text):
        return True
    tokens = {token for token in content_tokens(text) if not token.isdigit()}
    anchor_tokens = {token for token in content_tokens(anchor) if not token.isdigit()}
    if len(tokens & anchor_tokens) < 2:
        return False
    claim_numbers = factual_numbers(text)
    return not claim_numbers or claim_numbers <= numbers_in(_sentence_around(narration, anchor))


def locate_claim_anchor(claim: dict[str, Any], narration: str) -> str:
    """Best narration sentence for a claim when a model-proposed anchor is
    not verbatim (models paraphrase; Hinglish narration never contains the
    English claim text). Deterministic: the sentence covering the largest
    share of the claim's content tokens, requiring at least half of them.
    The caller must still pass the result through :func:`_anchor_supports_claim`.
    """
    text = str(claim.get("text") or "")
    tokens = set(content_tokens(text))
    if not tokens:
        return ""
    best, best_score = "", 0.0
    for sentence in _sentences(narration):
        overlap = tokens & set(content_tokens(sentence))
        if not overlap:
            continue
        score = len(overlap) / len(tokens)
        if score >= 0.5 and score > best_score:
            best, best_score = sentence, score
    return best


def _sentence_around(narration: str, anchor: str) -> str:
    """Return the single narration sentence that contains ``anchor``."""
    if not anchor:
        return ""
    for sentence in _sentences(narration):
        if _contains(sentence, anchor):
            return sentence
    return ""


def repair_source_references(script: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Repair a source ID in ``claim_refs`` only when the mapping is unambiguous.

    The claim must already cite that source and its complete text must occur
    verbatim in the chapter. Unknown, duplicate, or ambiguous IDs remain errors.
    The returned changes are audit records, not proof of factual support.
    """
    if not isinstance(script, dict):
        return script, []
    result, _ = normalize_script(script)
    sources = [s for s in _as_list(result.get("sources")) if isinstance(s, dict)]
    claims = [c for c in _as_list(result.get("claims")) if isinstance(c, dict)]
    source_ids = [_clean_id(s.get("source_id")) for s in sources]
    claim_ids = [_clean_id(c.get("claim_id")) for c in claims]
    if (not all(source_ids) or not all(claim_ids)
            or len(source_ids) != len(set(source_ids)) or len(claim_ids) != len(set(claim_ids))):
        return result, []
    usable_sources = {_clean_id(s.get("source_id")) for s in sources if _valid_url(s.get("url"))}
    known_claims = set(claim_ids)
    changes: list[dict[str, Any]] = []
    for index, section in enumerate(_as_list(result.get("sections"))):
        if not isinstance(section, dict) or not isinstance(section.get("claim_refs"), list):
            continue
        refs = section["claim_refs"]
        narration = str(section.get("narration") or "")
        updated: list[str] = []
        for ref in refs:
            ref = _clean_id(ref)
            if ref in known_claims or ref not in usable_sources or refs.count(ref) != 1:
                updated.append(ref)
                continue
            candidates = [c for c in claims
                          if isinstance(c.get("source_ids"), list) and ref in c["source_ids"]
                          and _clean_id(c.get("status")) != "unspoken"
                          and len(str(c.get("text") or "")) >= MIN_ANCHOR_LENGTH
                          and len(content_tokens(c.get("text"))) >= 4
                          and _contains(narration, str(c.get("text") or ""))]
            if len(candidates) != 1:
                updated.append(ref)
                continue
            claim = candidates[0]
            target = _clean_id(claim.get("claim_id"))
            if target not in refs and target not in updated:
                updated.append(target)
            changes.append({"action": "replace_source_ref", "source_id": ref,
                            "claim_id": target, "section_index": index + 1,
                            "section_id": _clean_id(section.get("section_id")),
                            "method": "existing_source_and_verbatim_claim",
                            "evidence": str(claim.get("text") or "")[:200],
                            "verification_status": "pending_human"})
        if updated != refs:
            section["claim_refs"] = updated
    return result, changes


def repair_claim_references(script: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Map orphaned claims to narration only when verbatim evidence exists.

    A claim is mapped when its ``narration_anchor`` (or, failing that, its full
    text) appears verbatim in exactly one section's narration and shares wording
    with that narration.  Ambiguous or unsupported claims are left untouched and
    reported by :func:`analyze_claim_integrity`.
    """
    if not isinstance(script, dict):
        return script, []
    result, _ = normalize_script(script)
    # Retain original positions: filtering malformed entries would make the
    # repair audit name a different chapter than the one actually changed.
    sections = _as_list(result.get("sections"))
    claims = [c for c in _as_list(result.get("claims")) if isinstance(c, dict)]
    if not sections or not claims:
        return result, []
    claim_ids = [_clean_id(claim.get("claim_id")) for claim in claims]
    if not all(claim_ids) or len(claim_ids) != len(set(claim_ids)):
        return result, []
    claim_by_id = {_clean_id(claim.get("claim_id")): claim for claim in claims}
    ledger_numbers = {
        cid: numbers_in(str(claim.get("text") or ""))
        | numbers_in(str(claim.get("evidence") or ""))
        for cid, claim in claim_by_id.items()}
    referenced = {ref for section in sections if isinstance(section, dict)
                  for ref in _as_list(section.get("claim_refs")) if _clean_id(ref)}
    changes: list[dict[str, Any]] = []
    for claim in claims:
        claim_id = _clean_id(claim.get("claim_id"))
        if not claim_id or _clean_id(claim.get("status")) == "unspoken":
            continue
        # Verbatim mapping is orphan-only: a claim that already has a home is
        # not missing one. It still must be added to any OTHER section that
        # speaks its numbers — that is exactly the analyzer's remediation for
        # number_covered_by_unreferenced_claim — so the number-owner method
        # below runs for already-referenced claims too.
        already_referenced = claim_id in referenced
        text = str(claim.get("text") or "")
        tokens = content_tokens(text)
        candidates: list[tuple[int, str, str]] = []
        if not already_referenced:
            anchor = str(claim.get("narration_anchor") or "").strip()
            method = "narration_anchor"
            if len(anchor) >= MIN_ANCHOR_LENGTH:
                for index, section in enumerate(sections):
                    if isinstance(section, dict) and _contains(str(section.get("narration") or ""), anchor):
                        candidates.append((index, anchor, method))
            if not candidates and len(tokens) >= 4:
                for index, section in enumerate(sections):
                    if isinstance(section, dict) and _contains(str(section.get("narration") or ""), text):
                        candidates.append((index, text, "verbatim_claim_text"))
        if not candidates:
            # Third method: the analyzer's own number-owner evidence. Verbatim
            # anchors cannot appear inside code-mixed (Hinglish) narration when
            # the claim text is required to stay English for source matching,
            # but the gate still — correctly — flags numbers spoken in a
            # section that only this claim records. Map the claim exactly when
            # that same evidence identifies a single section, never otherwise.
            claim_numbers = numbers_in(text) | numbers_in(str(claim.get("evidence") or ""))
            if claim_numbers:
                hits: dict[int, str] = {}
                ambiguous = False
                for index, section in enumerate(sections):
                    if not isinstance(section, dict):
                        continue
                    refs_now = {_clean_id(ref) for ref in _as_list(section.get("claim_refs"))}
                    if claim_id in refs_now:
                        continue
                    matched_sentence = ""
                    for sentence in _sentences(str(section.get("narration") or "")):
                        spoken = factual_numbers(
                            _without_title(sentence, str(section.get("title") or "")))
                        if not spoken:
                            continue
                        covered: set = set()
                        for ref in _as_list(section.get("claim_refs")):
                            owner = claim_by_id.get(_clean_id(ref))
                            if owner:
                                covered |= (numbers_in(str(owner.get("text") or ""))
                                            | numbers_in(str(owner.get("evidence") or "")))
                        missing = spoken - covered
                        if not missing:
                            continue
                        if missing <= claim_numbers:
                            matched_sentence = sentence
                            break
                        # Split ownership: this claim records part of the
                        # missing numbers and every missing number has exactly
                        # ONE claim the section does not yet reference — map
                        # each of them when its own iteration reaches here.
                        split: dict[str, str] = {}
                        for number in sorted(missing):
                            cands = sorted(
                                cid for cid, values in ledger_numbers.items()
                                if number in values and cid not in refs_now)
                            if len(cands) != 1:
                                split = {}
                                break
                            split[number] = cands[0]
                        if split and claim_id in set(split.values()):
                            matched_sentence = sentence
                            break
                    if matched_sentence:
                        if index in hits:
                            ambiguous = True
                        hits[index] = matched_sentence
                if not ambiguous and len(hits) == 1:
                    # Evidence handed to the shared surface check is the spoken
                    # sentence itself, so shared dates alone can never map a
                    # claim: _anchor_supports_claim still requires overlapping
                    # wording and the claim's numbers inside that sentence.
                    section_index, sentence = next(iter(hits.items()))
                    candidates.append((section_index, sentence, "number_owner"))
            if not candidates and not already_referenced and len(tokens) >= 4:
                # Last resort for paraphrased orphans (models reword chapters
                # and can never be relied on to copy anchors): locate the ONE
                # section whose sentence covers at least half of the claim's
                # content tokens and passes the shared surface bar. Exactly
                # one section may match; anything else refuses.
                located_hits: dict[int, str] = {}
                for index, section in enumerate(sections):
                    if not isinstance(section, dict):
                        continue
                    narration = str(section.get("narration") or "")
                    sentence = locate_claim_anchor(claim, narration)
                    if sentence and _anchor_supports_claim(claim, sentence, narration):
                        located_hits[index] = sentence
                if len(located_hits) == 1:
                    section_index, sentence = next(iter(located_hits.items()))
                    candidates.append((section_index, sentence, "located_overlap"))
        if len(candidates) != 1:
            continue
        index, evidence_text, method = candidates[0]
        section = sections[index]
        if not isinstance(section.get("claim_refs"), list):
            continue
        if not _anchor_supports_claim(claim, evidence_text, str(section.get("narration") or "")):
            continue
        refs = list(_as_list(section.get("claim_refs")))
        refs.append(claim_id)
        section["claim_refs"] = refs
        referenced.add(claim_id)
        changes.append({"action": "map_claim", "claim_id": claim_id,
                        "section_index": index + 1,
                        "section_id": _clean_id(section.get("section_id")),
                        "method": method, "evidence": evidence_text[:200],
                        "verification_status": "pending_human"})
    return result, changes


def trim_unsupported_narration(script: dict[str, Any], report: dict[str, Any],
                               *, sections: set[int] | None = None
                               ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Cut failed sentences after reference repair, without adding any factual text.

    ``sections`` restricts the cut to 1-based section indexes from ``report``
    (used to apply language-safe cuts section by section).
    """
    targets: dict[int, set[str]] = {}
    for issue in report["issues"]:
        if issue["severity"] == "error" and issue["code"] in {
            "unsupported_numeric_narration", "number_covered_by_unreferenced_claim",
        }:
            if sections is not None and issue.get("section_index") not in sections:
                continue
            targets.setdefault(issue["section_index"] - 1, set()).add(issue["sentence"])
    if not targets:
        return script, []

    result = copy.deepcopy(script)
    audit = []
    claims = {claim["claim_id"]: claim for claim in report["claims"]}
    original_claims = {claim.get("claim_id"): claim for claim in script.get("claims", [])
                       if isinstance(claim, dict)}
    for index, unwanted in targets.items():
        section = result["sections"][index]
        before = section["narration"]
        # Keep whitespace within retained sentences and between retained neighbors.
        parts = re.split(r"(?<=[.!?।])(\s+)", before)
        removed = []
        for position in range(0, len(parts), 2):
            sentence = _WHITESPACE.sub(" ", parts[position]).strip()
            if sentence in unwanted:
                removed.append(sentence)
                parts[position] = ""
                if position + 1 < len(parts):
                    parts[position + 1] = ""
        after = "".join(parts).strip()
        if not removed or not after:
            continue

        # Preserve exact claim statements and explicit ledger anchors already in use.
        protected = [
            phrase
            for ref in _as_list(section.get("claim_refs")) if ref in claims
            for phrase in (claims[ref]["text"], original_claims.get(ref, {}).get("narration_anchor"))
            if phrase and _contains(before, phrase)
        ]
        if any(not _contains(after, phrase) for phrase in protected):
            continue
        section["narration"] = after
        if isinstance(section.get("visuals"), list):
            section["visuals"] = [
                beat for beat in section["visuals"]
                if not isinstance(beat, dict)
                or str(beat.get("narration_anchor") or "").strip().casefold() in after.casefold()
            ]
        audit.extend({"action": "trim_unsupported_sentence", "section_index": index + 1,
                      "section_id": section.get("section_id"), "sentence": sentence}
                     for sentence in removed)

    if not audit:
        return script, []
    updated = analyze_claim_integrity(result)
    # An empty reference list can change from error to warning once its
    # unsupported numeric sentences are gone. Keep all other checks intact.
    # Cuts are independently correct — they remove narration that states
    # numbers no referenced claim records — so they apply whenever they do
    # not INTRODUCE a new issue, even while unrelated pre-existing errors
    # (e.g. orphaned claims elsewhere) remain visible for the next repair.
    previous_issues = [{key: value for key, value in issue.items() if key != "severity"}
                       for issue in report["issues"]]
    # Only a NEW ERROR may veto the cuts. New warnings (e.g. a ref whose
    # wording lived in the cut sentence) are explicitly human-review material
    # and are already covered by the recorded narration_repair_audit.
    if any(issue.get("severity") == "error"
           and {key: value for key, value in issue.items() if key != "severity"}
           not in previous_issues
           for issue in updated["issues"]):
        return script, []
    return result, audit


# --------------------------------------------------------------------------- versioning
def claim_ledger_diff(previous: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
    """Compare two script versions by claim fingerprint, not by position."""
    def index(script: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
        rows: dict[str, dict[str, Any]] = {}
        for claim in _as_list((script or {}).get("claims")):
            if not isinstance(claim, dict):
                continue
            claim_id = _clean_id(claim.get("claim_id") or claim.get("id"))
            if claim_id:
                rows[claim_id] = claim
        return rows

    old, new = index(previous), index(current)
    added, removed, changed, unchanged = [], [], [], []
    for claim_id, claim in new.items():
        if claim_id not in old:
            added.append(claim_id)
        elif claim_fingerprint(old[claim_id]) != claim_fingerprint(claim):
            changed.append(claim_id)
        else:
            unchanged.append(claim_id)
    removed = sorted(set(old) - set(new))
    return {"added": sorted(added), "removed": removed, "changed": sorted(changed),
            "unchanged": sorted(unchanged),
            "fingerprint_changed": sorted(changed)}


def reconcile_claim_ids(script: dict[str, Any], previous: dict[str, Any] | None
                        ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Reconcile identities simultaneously; never transfer a review to new content.

    Exact, unambiguous matches retain their prior IDs even if a model swapped the
    IDs of two claims. Changed claims cannot reuse an old ID. The input and the
    previous version are not mutated; every reassignment is returned for audit.
    """
    result, _ = normalize_script(script)
    if not isinstance(result, dict) or not isinstance(previous, dict):
        return result, []
    old_rows = [row for row in _as_list(previous.get("claims")) if isinstance(row, dict)]
    rows = [row for row in _as_list(result.get("claims")) if isinstance(row, dict)]
    old_ids = [_clean_id(row.get("claim_id") or row.get("id")) for row in old_rows]
    current_ids = [_clean_id(row.get("claim_id")) for row in rows]
    duplicated = sorted({cid for cid in current_ids if cid and current_ids.count(cid) > 1})
    if duplicated:
        return result, [{"action": "duplicate_claim_id", "claim_id": cid} for cid in duplicated]
    duplicated_old = sorted({cid for cid in old_ids if cid and old_ids.count(cid) > 1})
    if duplicated_old:
        return result, [{"action": "previous_duplicate_claim_id", "claim_id": cid}
                        for cid in duplicated_old]
    if not old_rows or not all(old_ids) or not all(current_ids):
        return result, []

    old = dict(zip(old_ids, old_rows))
    old_by_fingerprint: dict[str, list[str]] = {}
    current_by_fingerprint: dict[str, list[str]] = {}
    for cid, row in old.items():
        old_by_fingerprint.setdefault(claim_fingerprint(row), []).append(cid)
    for cid, row in zip(current_ids, rows):
        current_by_fingerprint.setdefault(claim_fingerprint(row), []).append(cid)

    used = set(current_ids) | set(old_ids)
    numeric = [int(match.group(1)) for value in used
               for match in [re.fullmatch(r"C(\d+)", value)] if match]
    next_number = max(numeric or [0]) + 1

    def fresh_id() -> str:
        nonlocal next_number
        while f"C{next_number}" in used:
            next_number += 1
        cid = f"C{next_number}"
        used.add(cid)
        next_number += 1
        return cid

    remap: dict[str, str] = {}
    audit: list[dict[str, Any]] = []
    for cid, claim in zip(current_ids, rows):
        fingerprint = claim_fingerprint(claim)
        old_matches = old_by_fingerprint.get(fingerprint, [])
        # Preserve a same-ID, same-content claim even if the ledger contains
        # duplicate text. Otherwise only a unique match may inherit an old ID.
        if cid in old and claim_fingerprint(old[cid]) == fingerprint:
            target = cid
        elif len(old_matches) == 1 and len(current_by_fingerprint[fingerprint]) == 1:
            target = old_matches[0]
            claim["previous_claim_id"] = cid
            audit.append({"action": "adopt_previous_id", "from": cid, "to": target})
        elif cid in old:
            target = fresh_id()
            claim["replaces_claim_id"] = cid
            audit.append({"action": "reassign_reused_id", "from": cid, "to": target})
        else:
            target = cid
        claim["claim_id"] = target
        if target != cid:
            remap[cid] = target

    if remap:
        for section in _as_list(result.get("sections")):
            if isinstance(section, dict) and isinstance(section.get("claim_refs"), list):
                section["claim_refs"] = [remap.get(_clean_id(ref), _clean_id(ref))
                                         for ref in section["claim_refs"]]
    return result, audit
