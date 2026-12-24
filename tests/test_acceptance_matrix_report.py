"""Regression tests for the honest 15-case Acceptance Matrix Report (§24 & §26)."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts.acceptance_matrix_report import (
    ACCEPTANCE_MATRIX_15,
    evaluate_acceptance_matrix,
    render_markdown,
    write_matrix_report,
)


def _write_scorecard(case_dir: Path, *, earned: float, gates_pass: bool = True, unmeasured=None):
    case_dir.mkdir(parents=True, exist_ok=True)
    gates = {
        name: {"status": "PASS" if gates_pass else ("FAIL" if name == "licensing" else "PASS"),
               "passed": gates_pass if name != "licensing" else gates_pass}
        for name in ("technical_media", "factual", "licensing", "authorization")
    }
    if not gates_pass:
        gates["licensing"] = {"status": "FAIL", "passed": False}
    (case_dir / "production_scorecard.json").write_text(json.dumps({
        "total_earned": earned,
        "unmeasured_categories": list(unmeasured or []),
        "mandatory_gates": gates,
        "all_mandatory_gates_pass": gates_pass,
    }), encoding="utf-8")


class AcceptanceMatrixReportTests(unittest.TestCase):
    def test_exact_15_cases_default_to_not_run_and_never_ready(self):
        rep = evaluate_acceptance_matrix()
        self.assertEqual(rep["total_cases"], 15)
        self.assertEqual(len(ACCEPTANCE_MATRIX_15), 15)
        self.assertEqual(rep["cases_not_run"], 15)
        self.assertEqual(rep["cases_certified"], 0)
        self.assertFalse(rep["overall_ready"])

    def test_high_score_cannot_override_failed_mandatory_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_scorecard(root / "GS-EN-30S", earned=99.0, gates_pass=False)
            _write_scorecard(root / "DN-EN-30S", earned=97.0, gates_pass=True, unmeasured=["sound_design"])
            rep = evaluate_acceptance_matrix(builds_root=root)
            by_id = {c["id"]: c for c in rep["cases"]}
            self.assertEqual(by_id["GS-EN-30S"]["status"], "FAILED")
            self.assertIn("licensing", by_id["GS-EN-30S"]["detail"])
            self.assertEqual(by_id["DN-EN-30S"]["status"], "PENDING_MEASUREMENTS")
            self.assertEqual(rep["cases_certified"], 0)
            self.assertFalse(rep["overall_ready"])

    def test_ready_only_when_all_15_certified_and_3x_consecutive_met(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for case in ACCEPTANCE_MATRIX_15:
                _write_scorecard(root / case["id"], earned=96.0, gates_pass=True)
            not_ready = evaluate_acceptance_matrix(
                builds_root=root,
                consecutive_passes={"general_shorts": 3, "daily_news": 2, "documentary": 3},
            )
            self.assertEqual(not_ready["cases_certified"], 15)
            self.assertFalse(not_ready["overall_ready"])

            ready = evaluate_acceptance_matrix(
                builds_root=root,
                consecutive_passes={"general_shorts": 3, "daily_news": 3, "documentary": 3},
            )
            self.assertTrue(ready["overall_ready"])
            jpath, mpath = write_matrix_report(ready, root / "out")
            self.assertTrue(jpath.is_file())
            self.assertTrue(mpath.is_file())
            self.assertIn("`True`", render_markdown(ready))


if __name__ == "__main__":
    unittest.main()
