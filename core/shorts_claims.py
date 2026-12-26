"""Shorts claim-level factual traceability (Phase 7: factual accuracy).

Long-form productions run an ALL-or-NOTHING source audit with passage-level
corroboration. Shorts historically had no claims contract at all, so the
factual scorecard gate stayed unmeasured. This module closes the structural
half of that gap for Shorts, honestly:

* the script may carry a bounded ``claims`` array (claim_id, text, claim_type,
  source_ids, evidence) and scenes may reference claims through ``claim_refs``;
* validation is structural: every claim's source_ids must reference sources
  that exist in the script's ``sources`` list (which the script engine fills
  from retrieved research leads), every scene ``claim_refs`` entry must
  reference an existing claim, and a claim with no source_ids is recorded as
  explicitly unverified — never as verified;
* the report (``claim_report.json``) is written into the build as evidence for
  the factual gate, with ``method: structural_traceability_v1`` so no reader
  mistakes citation traceability for passage-level corroboration (that
  remains the long-form audit's job plus mandatory human review).

Fail-closed: a structurally invalid claims contract refuses the script —
it never reaches narration with citations that point nowhere.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REPORT_SCHEMA = "studio.shorts_claim_report.v1"
METHOD = "structural_traceability_v1"
CLAIM_ID_PATTERN = re.compile(r"^C[0-9]{1,3}$")
SOURCE_ID_PATTERN = re.compile(r"^S[0-9]{1,3}$")
CLAIM_TYPES = frozenset({"fact", "estimate", "allegation", "analysis"})
MAX_CLAIMS = 24
MAX_CLAIM_CHARS = 300


class ShortsClaimError(ValueError):
    """The claims contract is structurally invalid; the script is refused."""


def _clean(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def validate_shorts_claims(script: dict) -> list[dict]:
    """Validate the claims contract; raises :class:`ShortsClaimError` when broken.

    Returns the normalized claims list (empty when the script declares none —
    an honest script with no material factual assertions is allowed).
    """
    if not isinstance(script, dict):
        raise ShortsClaimError("Expected a script dict")
    claims = script.get("claims")
    if claims is None:
        claims = []
    if not isinstance(claims, list) or len(claims) > MAX_CLAIMS:
        raise ShortsClaimError(f"claims must be a list of at most {MAX_CLAIMS} entries")
    source_ids = {str(source.get("source_id") or "") for source in (script.get("sources") or [])
                  if isinstance(source, dict)}
    normalized, seen_ids = [], set()
    for index, claim in enumerate(claims, start=1):
        if not isinstance(claim, dict):
            raise ShortsClaimError(f"claim {index} is not an object")
        claim_id = _clean(claim.get("claim_id"), 12)
        if not CLAIM_ID_PATTERN.match(claim_id):
            raise ShortsClaimError(f"claim {index}: claim_id must match C<number> (got {claim_id!r})")
        if claim_id in seen_ids:
            raise ShortsClaimError(f"duplicate claim_id {claim_id}")
        seen_ids.add(claim_id)
        text = _clean(claim.get("text"), MAX_CLAIM_CHARS)
        if len(text) < 8:
            raise ShortsClaimError(f"{claim_id}: claim text is missing or too short")
        claim_type = _clean(claim.get("claim_type"), 12).lower()
        if claim_type not in CLAIM_TYPES:
            raise ShortsClaimError(f"{claim_id}: claim_type must be one of {sorted(CLAIM_TYPES)}")
        references = claim.get("source_ids") or []
        if not isinstance(references, list) or any(not SOURCE_ID_PATTERN.match(str(ref)) for ref in references):
            raise ShortsClaimError(f"{claim_id}: source_ids must be a list of S<number> ids")
        unknown = [str(ref) for ref in references if str(ref) not in source_ids]
        if unknown:
            raise ShortsClaimError(
                f"{claim_id}: source_ids reference unknown sources {unknown}; "
                "citations must point to the script's sources list")
        evidence = _clean(claim.get("evidence"), MAX_CLAIM_CHARS)
        if references and not evidence:
            raise ShortsClaimError(f"{claim_id}: a cited claim needs an evidence note")
        normalized.append({"claim_id": claim_id, "text": text, "claim_type": claim_type,
                           "source_ids": [str(ref) for ref in references],
                           "evidence": evidence,
                           "verification": "cited_traceable" if references else "explicitly_unverified"})
    scene_refs = set()
    for number, scene in enumerate((script.get("scenes") or []), start=1):
        if not isinstance(scene, dict):
            continue
        refs = scene.get("claim_refs") or []
        if not isinstance(refs, list):
            raise ShortsClaimError(f"scene {number}: claim_refs must be a list")
        for ref in refs:
            ref = str(ref)
            if ref not in seen_ids:
                raise ShortsClaimError(f"scene {number}: claim_refs references unknown claim {ref!r}")
            scene_refs.add(ref)
    return normalized


def claim_report(script: dict) -> dict:
    """Build the factual-gate evidence report for a Shorts script.

    Raises on structural violations (defense in depth: generation already
    validated, the build re-checks before writing evidence).
    """
    claims = validate_shorts_claims(script)
    scene_refs = set()
    for scene in (script.get("scenes") or []):
        if isinstance(scene, dict):
            scene_refs.update(str(ref) for ref in (scene.get("claim_refs") or []))
    linked = sum(1 for claim in claims if claim["claim_id"] in scene_refs)
    cited = sum(1 for claim in claims if claim["source_ids"])
    sources = script.get("sources") or []
    return {
        "schema": REPORT_SCHEMA,
        "method": METHOD,
        "claim_count": len(claims),
        "linked_claim_count": linked,
        "cited_claim_count": cited,
        "explicitly_unverified_claim_count": len(claims) - cited,
        "source_count": len([s for s in sources if isinstance(s, dict)]),
        "error_count": 0,
        "errors": [],
        "claims": claims,
        "notice": ("Traceability evidence: claims are cited to retrieved research leads and "
                   "structurally verified. Passage-level corroboration is the long-form audit's "
                   "job; human review remains mandatory before any release."),
    }


def write_claim_report(build_dir: str | Path, script: dict) -> dict:
    """Validate and persist ``claim_report.json`` into the build directory."""
    report = claim_report(script)
    path = Path(build_dir) / "claim_report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
