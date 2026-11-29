"""Six-stage machine-readable production contract for long-form documentaries.

This audit is deliberately fail-closed. It checks evidence artifacts and explicit
machine-readable outcomes; it does not pretend that a model score proves truth,
authenticity, natural speech or copyright ownership.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


STAGES = (
    ("research", ("research_verification_report.json", "source_evidence_capture_report.json")),
    ("editorial", ("documentary_editorial_report.json",)),
    ("visual", ("visual_review_report.json", "visual_consistency_report.json")),
    ("audio", ("documentary_audio_contract.json", "audio_quality_report.json")),
    ("edit", ("edit_decision_list.json", "documentary_finishing_report.json")),
    ("certification", ("quality_report.json", "release_metadata.json")),
)


def _load(root: Path, name: str) -> tuple[dict[str, Any] | None, str | None]:
    path = root / name
    if not path.is_file():
        return None, f"Required artifact is missing: {name}"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, f"Cannot read {name}: {type(exc).__name__}: {exc}"
    if not isinstance(value, dict):
        return None, f"Artifact {name} must contain a JSON object"
    return value, None


def _check_research(root: Path) -> list[str]:
    report, error = _load(root, "research_verification_report.json")
    capture, capture_error = _load(root, "source_evidence_capture_report.json")
    issues = [item for item in (error, capture_error) if item]
    if report is not None:
        claims = report.get("claims") or []
        sources = report.get("sources") or []
        if not claims:
            issues.append("Research report has no claim ledger")
        if not sources:
            issues.append("Research report has no source records")
        if report.get("fact_check_complete") is not True:
            issues.append("Research report has not completed claim-to-source verification")
        if report.get("coverage_review_required") is not False:
            issues.append("Research report still has unresolved claim-coverage review")
        for claim in claims:
            if claim.get("traceability_status") not in {"source_text_supported", "verified"}:
                issues.append(f"Claim {claim.get('claim_id', '?')} is not source-text-supported")
                break
    if capture is not None:
        if int(capture.get("failure_count") or 0) != 0:
            issues.append("One or more required source-page captures failed")
        if int(capture.get("capture_count") or 0) <= 0:
            issues.append("No source-page captures were recorded")
    return issues


def _check_editorial(root: Path, minimum_minutes: float, maximum_minutes: float) -> list[str]:
    report, error = _load(root, "documentary_editorial_report.json")
    issues = [error] if error else []
    if report is None:
        return issues
    if report.get("status") != "PASS":
        issues.append("Editorial report status is not PASS")
    runtime = report.get("measured_runtime_minutes")
    try:
        runtime = float(runtime)
    except (TypeError, ValueError):
        runtime = 0.0
    if not minimum_minutes <= runtime <= maximum_minutes:
        issues.append(
            f"Measured editorial runtime {runtime:.2f} min is outside "
            f"{minimum_minutes:.0f}–{maximum_minutes:.0f} min"
        )
    if report.get("blocking_issue_count", 0):
        issues.append("Editorial report contains blocking issues")
    return issues


def _check_visual(root: Path, max_stock_ratio: float) -> list[str]:
    report, error = _load(root, "visual_review_report.json")
    consistency, consistency_error = _load(root, "visual_consistency_report.json")
    issues = [item for item in (error, consistency_error) if item]
    if report is not None:
        shots = report.get("shots") or []
        if not shots:
            issues.append("Visual report contains no shot manifest")
        counts = report.get("shot_type_counts") or {}
        total = sum(int(value or 0) for value in counts.values())
        stock = int(counts.get("stock") or 0)
        if total and stock / total > max_stock_ratio:
            issues.append(
                f"Generic stock share {stock / total:.1%} exceeds {max_stock_ratio:.0%}"
            )
        unresolved = {"mismatch", "uncertain", "unavailable", "error", "skipped", "not_run"}
        for shot in shots:
            status = str((shot.get("semantic_screening") or {}).get("status") or "not_run").lower()
            if status in unresolved:
                issues.append(f"Visual semantic screening is unresolved for {shot.get('shot_id', '?')}")
                break
        archival = int(report.get("archival_shot_count") or 0)
        provenance = int(report.get("archival_provenance_complete_count") or 0)
        if provenance < archival:
            issues.append("One or more archival shots lack complete item-level provenance")
    if consistency is not None:
        if consistency.get("status") != "PASS":
            issues.append("Visual consistency report status is not PASS")
        summary = consistency.get("summary") or {}
        if int(summary.get("fail_count") or 0):
            issues.append("Visual consistency report contains severe failures")
    return issues


def _check_audio(root: Path) -> list[str]:
    report, error = _load(root, "audio_quality_report.json")
    issues = [error] if error else []
    contract, contract_error = _load(root, "documentary_audio_contract.json")
    issues.extend([contract_error] if contract_error else [])
    if report is None:
        return issues
    if report.get("status") != "PASS":
        issues.append("Audio quality report status is not PASS")
    provider = str(report.get("provider") or report.get("tts_provider") or "").lower()
    if any(term in provider for term in ("edge", "espeak", "robot")):
        issues.append(f"Disallowed documentary narration provider: {provider}")
    if contract is not None:
        if contract.get("status") != "PASS":
            issues.append(f"Documentary narration contract status is {contract.get('status') or 'missing'}")
        contract_provider = str(contract.get("provider") or "").lower()
        if contract_provider not in {"chatterbox", "nvidia_magpie"}:
            issues.append(f"Disallowed documentary narration contract provider: {contract_provider or 'missing'}")
        if contract.get("naturalness_assessment") != "not_automated":
            issues.append("Narration contract must not claim automated naturalness certification")
        if contract.get("human_listening_review_required") is not True:
            issues.append("Narration contract does not require complete human listening review")
    return issues


def _check_edit(root: Path, minimum_minutes: float, maximum_minutes: float) -> list[str]:
    report, error = _load(root, "edit_decision_list.json")
    issues = [error] if error else []
    if report is None:
        return issues
    qa = report.get("qa_report") or {}
    if qa.get("runtime_within_two_percent") is not True:
        issues.append("Edit decision list does not meet its runtime reconciliation check")
    if report.get("missing_asset_requests"):
        issues.append("Edit decision list contains missing visual assets")
    finishing, finishing_error = _load(root, "documentary_finishing_report.json")
    if finishing_error:
        issues.append(finishing_error)
    elif finishing is not None:
        if finishing.get("status") != "PASS":
            issues.append("Final documentary finishing report status is not PASS")
        if finishing.get("human_visual_review_required") is not True:
            issues.append("Finishing report must require human visual review")
        if finishing.get("human_audio_visual_sync_review_required") is not True:
            issues.append("Finishing report must require human audio/video sync review")
    runtime = qa.get("runtime_seconds")
    try:
        runtime_minutes = float(runtime) / 60.0
    except (TypeError, ValueError):
        runtime_minutes = 0.0
    if not minimum_minutes <= runtime_minutes <= maximum_minutes:
        issues.append("Edited programme runtime is outside the documentary runtime contract")
    return issues


def _check_certification(root: Path) -> list[str]:
    quality, quality_error = _load(root, "quality_report.json")
    metadata, metadata_error = _load(root, "release_metadata.json")
    issues = [item for item in (quality_error, metadata_error) if item]
    if quality is not None and quality.get("status") != "PASS":
        issues.append("Final technical quality report status is not PASS")
    if metadata is not None:
        if not str(metadata.get("title") or "").strip():
            issues.append("Release title is missing")
        if not str(metadata.get("description") or "").strip():
            issues.append("Release description is missing")
    return issues


def audit_documentary_stages(
    build_dir: str | Path,
    *,
    minimum_minutes: float = 18.0,
    maximum_minutes: float = 30.0,
    max_stock_ratio: float = 0.65,
) -> dict[str, Any]:
    """Evaluate all six stage contracts and write a machine-readable readiness report."""
    if minimum_minutes <= 0 or maximum_minutes < minimum_minutes:
        raise ValueError("Invalid documentary runtime bounds")
    if not 0.0 <= max_stock_ratio <= 1.0:
        raise ValueError("max_stock_ratio must be between 0 and 1")
    root = Path(build_dir).resolve()
    evaluators = (
        ("research", lambda: _check_research(root)),
        ("editorial", lambda: _check_editorial(root, minimum_minutes, maximum_minutes)),
        ("visual", lambda: _check_visual(root, max_stock_ratio)),
        ("audio", lambda: _check_audio(root)),
        ("edit", lambda: _check_edit(root, minimum_minutes, maximum_minutes)),
        ("certification", lambda: _check_certification(root)),
    )
    stages = []
    for name, evaluate in evaluators:
        issues = evaluate()
        stages.append({
            "stage": name,
            "status": "PASS" if not issues else "BLOCKED",
            "issues": issues,
        })
    blocked = [stage["stage"] for stage in stages if stage["status"] != "PASS"]
    report = {
        "schema_version": 1,
        "status": "PRODUCTION_READY" if not blocked else "EXPERIMENTAL",
        "stage_count": len(stages),
        "passed_stage_count": len(stages) - len(blocked),
        "blocked_stages": blocked,
        "stages": stages,
        "runtime_contract_minutes": [minimum_minutes, maximum_minutes],
        "limits": [
            "This is a deterministic artifact gate, not proof that claims are true.",
            "Semantic screening is fallible and cannot establish archival authenticity or rights ownership.",
            "Audio meters cannot prove naturalness; real listening tests remain necessary when changing voices or DSP.",
        ],
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "documentary_production_readiness.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report
