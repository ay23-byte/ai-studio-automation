#!/usr/bin/env python3
"""Honest 15-case Acceptance Matrix evaluator & scorecard aggregator (§24 & §26).

Scans real production build directories (or a JSON manifest mapping case IDs to
build directories) and computes an honest pass/fail/unmeasured matrix matching
the exact 15-case requirement in Master Engineering Mission §24:

  - General Shorts:  English 30s, Hindi 60s, Hinglish 90s
  - Daily News:      English 30s, Hindi 60s, Hinglish 90s
  - Documentary:     English/Hindi/Hinglish x 5m, 15m, 30m

Strict non-fabrication rules:
  - Missing case directories are ALWAYS reported as ``NOT_RUN``.
  - Unmeasured scorecards are NEVER counted as passing.
  - Any failing mandatory gate blocks certification even if score >= 95.
  - ``overall_ready`` is True ONLY when all 15/15 cases are CERTIFIED AND each
    of the 3 pipelines records >= 3 consecutive qualified passes.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

TARGET_SCORE = 95.0
TARGET_CONSECUTIVE = 3

ACCEPTANCE_MATRIX_15: tuple[dict[str, Any], ...] = (
    {"id": "GS-EN-30S", "pipeline": "general_shorts", "language": "english", "target_seconds": 30},
    {"id": "GS-HI-60S", "pipeline": "general_shorts", "language": "hindi", "target_seconds": 60},
    {"id": "GS-HG-90S", "pipeline": "general_shorts", "language": "hinglish", "target_seconds": 90},
    {"id": "DN-EN-30S", "pipeline": "daily_news", "language": "english", "target_seconds": 30},
    {"id": "DN-HI-60S", "pipeline": "daily_news", "language": "hindi", "target_seconds": 60},
    {"id": "DN-HG-90S", "pipeline": "daily_news", "language": "hinglish", "target_seconds": 90},
    {"id": "DOC-EN-5M", "pipeline": "documentary", "language": "english", "target_seconds": 300},
    {"id": "DOC-HI-5M", "pipeline": "documentary", "language": "hindi", "target_seconds": 300},
    {"id": "DOC-HG-5M", "pipeline": "documentary", "language": "hinglish", "target_seconds": 300},
    {"id": "DOC-EN-15M", "pipeline": "documentary", "language": "english", "target_seconds": 900},
    {"id": "DOC-HI-15M", "pipeline": "documentary", "language": "hindi", "target_seconds": 900},
    {"id": "DOC-HG-15M", "pipeline": "documentary", "language": "hinglish", "target_seconds": 900},
    {"id": "DOC-EN-30M", "pipeline": "documentary", "language": "english", "target_seconds": 1800},
    {"id": "DOC-HI-30M", "pipeline": "documentary", "language": "hindi", "target_seconds": 1800},
    {"id": "DOC-HG-30M", "pipeline": "documentary", "language": "hinglish", "target_seconds": 1800},
)
PIPELINES = ("general_shorts", "daily_news", "documentary")


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def _evaluate_case(case: dict[str, Any], build_dir: Path | None) -> dict[str, Any]:
    row = {
        "id": case["id"],
        "pipeline": case["pipeline"],
        "language": case["language"],
        "target_seconds": case["target_seconds"],
        "build_dir": str(build_dir) if build_dir else None,
        "status": "NOT_RUN",
        "score": None,
        "unmeasured_categories": [],
        "all_mandatory_gates_pass": False,
        "git_head": None,
        "detail": "no build directory supplied",
    }
    if build_dir is None or not build_dir.is_dir():
        return row

    sc = _load_json(build_dir / "production_scorecard.json")
    repro = _load_json(build_dir / "reproducibility_manifest.json")
    row["git_head"] = (repro or {}).get("git_head")

    if sc is None:
        row["status"] = "PENDING_MEASUREMENTS"
        row["detail"] = "production_scorecard.json missing"
        return row

    earned = sc.get("total_earned")
    unmeasured = list(sc.get("unmeasured_categories") or [])
    gates = sc.get("mandatory_gates") or {}
    # Independently re-verify gates rather than trusting a boolean flag alone.
    gates_ok = bool(gates) and all(
        isinstance(g, dict) and bool(g.get("passed")) and str(g.get("status") or "").upper() == "PASS"
        for g in gates.values()
    )
    row["score"] = float(earned) if isinstance(earned, (int, float)) else None
    row["unmeasured_categories"] = unmeasured
    row["all_mandatory_gates_pass"] = gates_ok

    if unmeasured:
        row["status"] = "PENDING_MEASUREMENTS"
        row["detail"] = f"{len(unmeasured)} unmeasured category(ies): {', '.join(unmeasured[:4])}"
    elif not gates_ok:
        failed = [k for k, g in gates.items() if not (isinstance(g, dict) and g.get("passed"))]
        row["status"] = "FAILED"
        row["detail"] = f"mandatory gate failure(s): {', '.join(failed) or 'missing gates'}"
    elif row["score"] is not None and row["score"] >= TARGET_SCORE:
        row["status"] = "CERTIFIED"
        row["detail"] = f"score={row['score']:.2f}/100, all mandatory gates PASS"
    else:
        row["status"] = "FAILED"
        row["detail"] = f"score={row['score']} below target {TARGET_SCORE}"
    return row


def evaluate_acceptance_matrix(
    case_dirs: dict[str, str | Path] | None = None,
    *,
    consecutive_passes: dict[str, int] | None = None,
    builds_root: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate all 15 canonical cases honestly from real build directories."""
    mapping: dict[str, Path] = {}
    if builds_root is not None:
        root = Path(builds_root)
        for case in ACCEPTANCE_MATRIX_15:
            cand = root / case["id"]
            if cand.is_dir():
                mapping[case["id"]] = cand
    for key, val in (case_dirs or {}).items():
        if val is not None:
            mapping[str(key).strip().upper()] = Path(val)

    rows = [_evaluate_case(case, mapping.get(case["id"])) for case in ACCEPTANCE_MATRIX_15]
    executed = sum(1 for r in rows if r["status"] != "NOT_RUN")
    certified = sum(1 for r in rows if r["status"] == "CERTIFIED")
    failed = sum(1 for r in rows if r["status"] == "FAILED")
    pending = sum(1 for r in rows if r["status"] == "PENDING_MEASUREMENTS")

    consec_input = consecutive_passes or {}
    consec_report = {
        p: {
            "passes": int(consec_input.get(p) or 0),
            "target": TARGET_CONSECUTIVE,
            "met": int(consec_input.get(p) or 0) >= TARGET_CONSECUTIVE,
        }
        for p in PIPELINES
    }
    all_consec_met = all(v["met"] for v in consec_report.values())
    overall_ready = (certified == len(ACCEPTANCE_MATRIX_15)) and all_consec_met

    return {
        "schema_version": 1,
        "target_score": TARGET_SCORE,
        "total_cases": len(ACCEPTANCE_MATRIX_15),
        "cases_executed": executed,
        "cases_certified": certified,
        "cases_failed": failed,
        "cases_pending_measurements": pending,
        "cases_not_run": len(ACCEPTANCE_MATRIX_15) - executed,
        "consecutive_passes": consec_report,
        "all_consecutive_targets_met": all_consec_met,
        "overall_ready": overall_ready,
        "cases": rows,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 15-Case Production Acceptance Matrix Report",
        "",
        f"- **Overall Certified Ready:** `{report['overall_ready']}`",
        f"- **Executed:** {report['cases_executed']} / {report['total_cases']} | "
        f"**Certified:** {report['cases_certified']} / {report['total_cases']} | "
        f"**Pending:** {report['cases_pending_measurements']} | "
        f"**Failed:** {report['cases_failed']} | "
        f"**Not Run:** {report['cases_not_run']}",
        "",
        "## Consecutive Pipeline Reliability (Target: 3/3 on unchanged commit)",
        "",
        "| Pipeline | Passes | Target | Met |",
        "|---|---:|---:|---|",
    ]
    for pipe, info in report["consecutive_passes"].items():
        lines.append(f"| `{pipe}` | {info['passes']} | {info['target']} | `{info['met']}` |")
    lines += [
        "",
        "## 15-Case Matrix",
        "",
        "| ID | Pipeline | Language | Target | Status | Score | Gates | Detail |",
        "|---|---|---|---:|---|---:|---|---|",
    ]
    for row in report["cases"]:
        score_s = "UNMEASURED" if row["score"] is None else f"{row['score']:.2f}"
        lines.append(
            f"| `{row['id']}` | `{row['pipeline']}` | {row['language']} | {row['target_seconds']}s "
            f"| `{row['status']}` | {score_s} | `{row['all_mandatory_gates_pass']}` | {row['detail']} |"
        )
    return "\n".join(lines) + "\n"


def write_matrix_report(report: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    jpath = out / "acceptance_matrix_report.json"
    mpath = out / "acceptance_matrix_report.md"
    jpath.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mpath.write_text(render_markdown(report), encoding="utf-8")
    return jpath, mpath


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builds-root", type=Path, default=None,
                        help="Directory containing subfolders named after case IDs (e.g. GS-EN-30S).")
    parser.add_argument("--manifest", type=Path, default=None,
                        help="Optional JSON file with {case_dirs: {...}, consecutive_passes: {...}}.")
    parser.add_argument("--output-dir", type=Path, default=Path("build/acceptance_matrix"))
    args = parser.parse_args(argv)

    case_dirs, consec = {}, {}
    if args.manifest and args.manifest.is_file():
        loaded = _load_json(args.manifest) or {}
        case_dirs = loaded.get("case_dirs") or {}
        consec = loaded.get("consecutive_passes") or {}

    report = evaluate_acceptance_matrix(case_dirs, consecutive_passes=consec, builds_root=args.builds_root)
    jpath, mpath = write_matrix_report(report, args.output_dir)
    print(f"Wrote {jpath} and {mpath} (certified={report['cases_certified']}/15, ready={report['overall_ready']})")
    return 0 if report["overall_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
