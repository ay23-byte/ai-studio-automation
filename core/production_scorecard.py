"""Measurable 100-point Production Quality Scorecard (honesty-first).

Implements the scoring rubric defined in the Master Engineering Mission:
- motion_graphics (20)
- cinematic_editing (15)
- natural_voiceover (15)
- visual_relevance_storytelling (15)
- animation_synchronization (10)
- factual_accuracy (10)
- sound_design (5)
- visual_consistency (5)
- production_reliability (5)
Total: 100 points. Certification target: >= 95 AND all mandatory gates PASS.

Strict non-fabrication invariant:
An unmeasured category receives ``earned = None`` and contributes ``0`` to the
earned total — it is NEVER given an assumed passing score. Mandatory factual,
licensing, authorization and technical-media gates are evaluated independently
of the numerical score so a high aesthetic score cannot override a gate failure.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

TARGET_SCORE = 95.0

MAX_POINTS: dict[str, int] = {
    "motion_graphics": 20,
    "cinematic_editing": 15,
    "natural_voiceover": 15,
    "visual_relevance_storytelling": 15,
    "animation_synchronization": 10,
    "factual_accuracy": 10,
    "sound_design": 5,
    "visual_consistency": 5,
    "production_reliability": 5,
}
assert sum(MAX_POINTS.values()) == 100


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def _score_motion_graphics(quality_report: dict | None,
                           visual_consistency: dict | None,
                           mg_summary: dict | None) -> tuple[float | None, str]:
    if not quality_report and not mg_summary:
        return None, "unmeasured: no video QA or motion-graphics summary provided"
    mx = MAX_POINTS["motion_graphics"]
    earned = float(mx)
    notes: list[str] = []
    if quality_report:
        m = quality_report.get("metrics") or {}
        if not m.get("has_video"):
            return 0.0, "no video stream"
        br = float(m.get("black_ratio") or 0.0)
        if br > 0.03:
            earned -= min(10.0, br * 100.0)
            notes.append(f"black_ratio={br:.1%}")
        fr = float(m.get("frozen_ratio") or 0.0)
        if fr > 0.35:
            earned -= min(6.0, (fr - 0.35) * 12.0)
            notes.append(f"frozen_ratio={fr:.1%}")
        fps = float(m.get("frame_rate") or 0.0)
        if fps and fps < 24:
            earned -= 3.0
            notes.append(f"fps={fps:g}")
    if mg_summary:
        fallback_ratio = float(mg_summary.get("fallback_card_ratio") or 0.0)
        if fallback_ratio > 0.25:
            earned -= min(8.0, (fallback_ratio - 0.25) * 16.0)
            notes.append(f"fallback_cards={fallback_ratio:.0%}")
        if mg_summary.get("style_bible_applied") is False:
            earned -= 2.0
            notes.append("no_style_bible")
    if visual_consistency:
        summary = visual_consistency.get("summary") or {}
        fails = int(summary.get("fail_count") or 0)
        if fails > 0:
            earned -= min(6.0, fails * 2.0)
            notes.append(f"visual_fails={fails}")
    return round(_clamp(earned, 0.0, mx), 2), ("; ".join(notes) or "technical media + motion checks passed")


def _score_cinematic_editing(quality_report: dict | None,
                             edit_report: dict | None,
                             editing_defects: dict | None = None) -> tuple[float | None, str]:
    if not quality_report and not edit_report and not editing_defects:
        return None, "unmeasured: no quality, edit-rhythm or editing-defect report provided"
    mx = MAX_POINTS["cinematic_editing"]
    earned = float(mx)
    notes: list[str] = []
    if quality_report:
        m = quality_report.get("metrics") or {}
        dups = len(m.get("near_duplicate_frame_pairs") or [])
        if dups >= 3:
            earned -= min(5.0, (dups - 2) * 1.2)
            notes.append(f"near_duplicate_pairs={dups}")
        av_diff = abs(float(m.get("av_duration_difference_seconds") or 0.0))
        if av_diff > 0.5:
            earned -= min(5.0, av_diff * 2.0)
            notes.append(f"av_diff={av_diff:.2f}s")
    if editing_defects:
        # The measured obvious-editing-defect gate (core/editing_defect_qa.py):
        # frozen segments and flash frames are exactly the "obvious defects"
        # the editing acceptance excludes.
        defects = int(len(editing_defects.get("issues") or []))
        if editing_defects.get("status") == "FAIL" and defects > 0:
            earned -= min(10.0, defects * 2.5)
            notes.append(f"editing_defects={defects}")
        elif editing_defects.get("status") == "PASS":
            notes.append("editing_defect_qa=PASS")
    if edit_report:
        cuts = int(edit_report.get("total_cuts") or 0)
        if cuts == 0:
            earned -= 4.0
            notes.append("no_edl_cuts")
        if edit_report.get("long_holds_exceeded"):
            earned -= min(4.0, float(edit_report["long_holds_exceeded"]))
            notes.append(f"long_holds={edit_report['long_holds_exceeded']}")
    return round(_clamp(earned, 0.0, mx), 2), ("; ".join(notes) or "editing rhythm + AV alignment passed")


def _score_natural_voiceover(narration_qa: dict | None) -> tuple[float | None, str]:
    if not narration_qa:
        return None, "unmeasured: no narration QA report provided"
    mx = MAX_POINTS["natural_voiceover"]
    status = str(narration_qa.get("status") or "").upper()
    if status not in {"PASS", "REVIEW", "FAIL"}:
        return None, "unmeasured: narration QA report missing status"
    wer = float(narration_qa.get("word_error_rate") or 0.0)
    earned = mx * _clamp(1.0 - wer * 2.5, 0.0, 1.0)
    notes: list[str] = [f"status={status}", f"wer={wer:.3f}"]
    speaker = narration_qa.get("speaker_status") or narration_qa.get("speaker_qa_status")
    if speaker and str(speaker).upper() != "PASS":
        earned = min(earned, mx * 0.5)
        notes.append(f"speaker={speaker}")
    if status == "FAIL":
        earned = min(earned, mx * 0.3)
    elif status == "REVIEW":
        earned = min(earned, mx * 0.75)
    return round(_clamp(earned, 0.0, mx), 2), "; ".join(notes)


def _score_visual_relevance(semantic_qa: dict | None) -> tuple[float | None, str]:
    if not semantic_qa:
        return None, "unmeasured: no multimodal/semantic visual relevance report provided"
    mx = MAX_POINTS["visual_relevance_storytelling"]
    total = int(semantic_qa.get("shot_count") or semantic_qa.get("total") or 0)
    passed = int(semantic_qa.get("pass_count") or semantic_qa.get("relevant") or 0)
    if total <= 0:
        return None, "unmeasured: zero inspected shots"
    ratio = _clamp(passed / total, 0.0, 1.0)
    note = f"{passed}/{total} shots passed relevance inspection"
    method = str(semantic_qa.get("method") or "")
    if method == "deterministic_subject_overlap_v1":
        note += (" (deterministic brief/asset overlap, not semantic vision screening; "
                 "human review still mandatory)")
    elif method == "fallback_card_from_scene_text":
        note += " (fallback-card construction only)"
    return round(mx * ratio, 2), note


def _score_animation_sync(sync_qa: dict | None) -> tuple[float | None, str]:
    if not sync_qa:
        return None, "unmeasured: no narration-animation sync QA report provided"
    mx = MAX_POINTS["animation_synchronization"]
    status = str(sync_qa.get("status") or "").upper()
    if status == "PASS":
        return float(mx), "sync QA PASS"
    if status == "REVIEW":
        return round(mx * 0.65, 2), f"sync QA REVIEW ({sync_qa.get('issues') or 'see report'})"
    if status == "FAIL":
        return 0.0, f"sync QA FAIL ({sync_qa.get('issues') or 'see report'})"
    return None, "unmeasured: sync QA report missing status"


def _score_factual_accuracy(claim_report: dict | None) -> tuple[float | None, str]:
    if not claim_report:
        return None, "unmeasured: no research/claim integrity report provided"
    mx = MAX_POINTS["factual_accuracy"]
    errors = int(claim_report.get("error_count") or len(claim_report.get("errors") or []))
    claims = int(claim_report.get("claim_count") or 0)
    linked = int(claim_report.get("linked_claim_count") or claims)
    if errors > 0:
        return 0.0, f"{errors} claim-integrity error(s)"
    if claims <= 0:
        return None, "unmeasured: zero structured claims"
    ratio = _clamp(linked / claims, 0.0, 1.0)
    note = f"{linked}/{claims} claims linked, 0 integrity errors"
    if str(claim_report.get("schema") or "") == "studio.shorts_claim_report.v1":
        unverified = int(claim_report.get("explicitly_unverified_claim_count") or 0)
        note += (f", {unverified} explicitly unverified"
                 " (structural traceability, not passage-level corroboration)")
    return round(mx * ratio, 2), note


def _score_sound_design(audio_report: dict | None,
                        quality_report: dict | None) -> tuple[float | None, str]:
    if not audio_report and not (quality_report and (quality_report.get("metrics") or {}).get("has_audio")):
        return None, "unmeasured: no audio production report or audio metrics"
    mx = MAX_POINTS["sound_design"]
    earned = float(mx)
    notes: list[str] = []
    if quality_report:
        m = quality_report.get("metrics") or {}
        if not m.get("has_audio"):
            return 0.0, "no audio stream"
        vol = m.get("mean_volume_db")
        if vol is not None:
            vol_f = float(vol)
            if vol_f < -50:
                return 0.0, f"effectively silent ({vol_f:.1f} dB)"
            if vol_f < -35:
                earned -= 2.0
                notes.append(f"quiet={vol_f:.1f}dB")
        sil = float(m.get("silence_seconds") or 0.0)
        dur = float(m.get("duration_seconds") or 0.0)
        if dur > 0 and sil > max(5.0, dur * 0.08):
            earned -= 1.5
            notes.append(f"silence={sil:.1f}s")
    if audio_report:
        mix = audio_report.get("mix_policy") or {}
        if not mix.get("sidechain_ducking"):
            earned -= 1.0
            notes.append("no_sidechain_ducking")
        if audio_report.get("mastering_status") == "FAIL":
            earned -= 2.5
            notes.append("mastering_fail")
    return round(_clamp(earned, 0.0, mx), 2), ("; ".join(notes) or "audio levels + mix policy passed")


def _score_visual_consistency(visual_consistency: dict | None) -> tuple[float | None, str]:
    if not visual_consistency:
        return None, "unmeasured: no visual consistency report provided"
    mx = MAX_POINTS["visual_consistency"]
    status = str(visual_consistency.get("status") or "").upper()
    if status == "PASS":
        return float(mx), "visual consistency PASS"
    if status == "REVIEW":
        return round(mx * 0.7, 2), "visual consistency REVIEW (check outliers)"
    if status == "FAIL":
        return 0.0, "visual consistency FAIL"
    return None, "unmeasured: missing status"


def _score_reliability(reliability_report: dict | None) -> tuple[float | None, str]:
    if not reliability_report:
        return None, "unmeasured: no pipeline reliability/recovery record provided"
    mx = MAX_POINTS["production_reliability"]
    consec = int(reliability_report.get("consecutive_passes") or 0)
    target = max(1, int(reliability_report.get("target_consecutive_passes") or 3))
    earned = mx * _clamp(consec / target, 0.0, 1.0)
    return round(earned, 2), f"{consec}/{target} consecutive qualified passes"


def evaluate_production_scorecard(
    *,
    quality_report: dict[str, Any] | None = None,
    visual_consistency: dict[str, Any] | None = None,
    narration_qa: dict[str, Any] | None = None,
    semantic_qa: dict[str, Any] | None = None,
    sync_qa: dict[str, Any] | None = None,
    claim_report: dict[str, Any] | None = None,
    audio_report: dict[str, Any] | None = None,
    edit_report: dict[str, Any] | None = None,
    editing_defects: dict[str, Any] | None = None,
    mg_summary: dict[str, Any] | None = None,
    licence_report: dict[str, Any] | None = None,
    auth_report: dict[str, Any] | None = None,
    reliability_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute a strictly honest 100-point scorecard with independent mandatory gates."""
    scorers = {
        "motion_graphics": _score_motion_graphics(quality_report, visual_consistency, mg_summary),
        "cinematic_editing": _score_cinematic_editing(quality_report, edit_report, editing_defects),
        "natural_voiceover": _score_natural_voiceover(narration_qa),
        "visual_relevance_storytelling": _score_visual_relevance(semantic_qa),
        "animation_synchronization": _score_animation_sync(sync_qa),
        "factual_accuracy": _score_factual_accuracy(claim_report),
        "sound_design": _score_sound_design(audio_report, quality_report),
        "visual_consistency": _score_visual_consistency(visual_consistency),
        "production_reliability": _score_reliability(reliability_report),
    }

    categories: dict[str, dict[str, Any]] = {}
    total_earned = 0.0
    measured_max = 0
    unmeasured: list[str] = []
    for name, (earned, evidence) in scorers.items():
        mx = MAX_POINTS[name]
        if earned is None:
            unmeasured.append(name)
        else:
            total_earned += earned
            measured_max += mx
        categories[name] = {
            "max_points": mx,
            "earned_points": earned,
            "measured": earned is not None,
            "evidence": evidence,
        }

    # Independent mandatory gates (never overridden by aesthetic score)
    def _gate(name: str, report: dict | None, evaluator) -> dict[str, Any]:
        if report is None:
            return {"name": name, "status": "UNMEASURED", "passed": False, "detail": "no report provided"}
        ok, detail = evaluator(report)
        return {"name": name, "status": "PASS" if ok else "FAIL", "passed": bool(ok), "detail": detail}

    gates = {
        "technical_media": _gate(
            "technical_media", quality_report,
            lambda r: (str(r.get("status")).upper() in {"PASS", "REVIEW"} and not (r.get("issues") or []),
                       f"status={r.get('status')}, issues={len(r.get('issues') or [])}"),
        ),
        "factual": _gate(
            "factual", claim_report,
            lambda r: (int(r.get("error_count") or len(r.get("errors") or [])) == 0 and int(r.get("claim_count") or 0) > 0,
                       f"errors={int(r.get('error_count') or len(r.get('errors') or []))}, claims={int(r.get('claim_count') or 0)}"),
        ),
        "licensing": _gate(
            "licensing", licence_report,
            lambda r: (int(r.get("blocked_count") or len(r.get("blocked") or [])) == 0,
                       f"blocked={int(r.get('blocked_count') or len(r.get('blocked') or []))}"),
        ),
        "authorization": _gate(
            "authorization", auth_report,
            lambda r: (str(r.get("visibility") or "private").lower() == "private" and bool(r.get("authorized")),
                       f"visibility={r.get('visibility')}, authorized={bool(r.get('authorized'))}"),
        ),
    }
    all_gates_pass = all(g["passed"] for g in gates.values())
    total_earned = round(total_earned, 2)
    certified = bool(all_gates_pass and not unmeasured and total_earned >= TARGET_SCORE)

    return {
        "schema_version": 1,
        "target_score": TARGET_SCORE,
        "total_earned": total_earned,
        "total_possible": 100,
        "measured_possible": measured_max,
        "unmeasured_categories": unmeasured,
        "categories": categories,
        "mandatory_gates": gates,
        "all_mandatory_gates_pass": all_gates_pass,
        "certified": certified,
        "status": "CERTIFIED" if certified else ("PENDING_MEASUREMENTS" if unmeasured else "NOT_CERTIFIED"),
    }


def write_scorecard(scorecard: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    """Write machine-readable JSON and readable Markdown scorecard files."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "production_scorecard.json"
    md_path = out / "production_scorecard.md"
    json_path.write_text(json.dumps(scorecard, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Production Quality Scorecard",
        "",
        f"- **Status:** `{scorecard['status']}`",
        f"- **Earned (measured only):** **{scorecard['total_earned']} / 100** "
        f"(measured denominator: {scorecard['measured_possible']} / 100; target ≥ {scorecard['target_score']})",
        f"- **All mandatory gates pass:** `{scorecard['all_mandatory_gates_pass']}`",
        "",
        "| Category | Earned | Max | Evidence |",
        "|---|---:|---:|---|",
    ]
    for name, row in scorecard["categories"].items():
        earned = "UNMEASURED (0)" if row["earned_points"] is None else f"{row['earned_points']:.2f}"
        lines.append(f"| `{name}` | {earned} | {row['max_points']} | {row['evidence']} |")
    lines += ["", "## Mandatory Independent Gates", "", "| Gate | Status | Detail |", "|---|---|---|"]
    for name, gate in scorecard["mandatory_gates"].items():
        lines.append(f"| `{name}` | `{gate['status']}` | {gate['detail']} |")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path
