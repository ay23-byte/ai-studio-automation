"""Tests for the honesty-first 100-point Production Quality Scorecard."""
from core.production_scorecard import (
    MAX_POINTS,
    TARGET_SCORE,
    evaluate_production_scorecard,
    write_scorecard,
)


def test_rubric_totals_exactly_100():
    assert sum(MAX_POINTS.values()) == 100
    assert TARGET_SCORE == 95.0


def test_unmeasured_categories_score_zero_and_block_certification():
    sc = evaluate_production_scorecard()
    assert sc["total_earned"] == 0.0
    assert sc["measured_possible"] == 0
    assert len(sc["unmeasured_categories"]) == 9
    assert sc["all_mandatory_gates_pass"] is False
    assert sc["certified"] is False
    assert sc["status"] == "PENDING_MEASUREMENTS"
    for cat in sc["categories"].values():
        assert cat["earned_points"] is None
        assert cat["measured"] is False


def test_mandatory_gate_failure_prevents_certification_even_with_high_score():
    sc = evaluate_production_scorecard(
        quality_report={"status": "PASS", "issues": [], "metrics": {
            "has_video": True, "has_audio": True, "black_ratio": 0.0,
            "frozen_ratio": 0.0, "frame_rate": 30.0, "mean_volume_db": -16.0,
            "silence_seconds": 0.5, "duration_seconds": 60.0,
            "near_duplicate_frame_pairs": [], "av_duration_difference_seconds": 0.05,
        }},
        visual_consistency={"status": "PASS", "summary": {"fail_count": 0}},
        narration_qa={"status": "PASS", "word_error_rate": 0.0, "speaker_status": "PASS"},
        semantic_qa={"shot_count": 10, "pass_count": 10},
        sync_qa={"status": "PASS"},
        claim_report={"error_count": 0, "claim_count": 12, "linked_claim_count": 12},
        audio_report={"mix_policy": {"sidechain_ducking": True}, "mastering_status": "PASS"},
        edit_report={"total_cuts": 18, "long_holds_exceeded": 0},
        mg_summary={"fallback_card_ratio": 0.0, "style_bible_applied": True},
        licence_report={"blocked_count": 1},  # mandatory gate failure!
        auth_report={"visibility": "private", "authorized": True},
        reliability_report={"consecutive_passes": 3, "target_consecutive_passes": 3},
    )
    assert sc["total_earned"] == 100.0
    assert sc["mandatory_gates"]["licensing"]["passed"] is False
    assert sc["all_mandatory_gates_pass"] is False
    assert sc["certified"] is False
    assert sc["status"] == "NOT_CERTIFIED"


def test_full_passing_scorecard_certifies_and_serializes(tmp_path):
    sc = evaluate_production_scorecard(
        quality_report={"status": "PASS", "issues": [], "metrics": {
            "has_video": True, "has_audio": True, "black_ratio": 0.0,
            "frozen_ratio": 0.0, "frame_rate": 30.0, "mean_volume_db": -15.5,
            "silence_seconds": 0.0, "duration_seconds": 60.0,
            "near_duplicate_frame_pairs": [], "av_duration_difference_seconds": 0.02,
        }},
        visual_consistency={"status": "PASS", "summary": {"fail_count": 0}},
        narration_qa={"status": "PASS", "word_error_rate": 0.0, "speaker_status": "PASS"},
        semantic_qa={"shot_count": 8, "pass_count": 8},
        sync_qa={"status": "PASS"},
        claim_report={"error_count": 0, "claim_count": 10, "linked_claim_count": 10},
        audio_report={"mix_policy": {"sidechain_ducking": True}, "mastering_status": "PASS"},
        edit_report={"total_cuts": 15, "long_holds_exceeded": 0},
        mg_summary={"fallback_card_ratio": 0.0, "style_bible_applied": True},
        licence_report={"blocked_count": 0},
        auth_report={"visibility": "private", "authorized": True},
        reliability_report={"consecutive_passes": 3, "target_consecutive_passes": 3},
    )
    assert sc["total_earned"] == 100.0
    assert sc["certified"] is True
    assert sc["status"] == "CERTIFIED"
    jp, mp = write_scorecard(sc, tmp_path)
    assert jp.is_file() and mp.is_file()
    assert "CERTIFIED" in mp.read_text(encoding="utf-8")


class EditingDefectScorecardTests(unittest.TestCase):
    """The measured obvious-editing-defect gate feeds cinematic_editing (editing mission)."""

    def test_defect_report_deducts_and_measures(self):
        report = production_scorecard.evaluate_production_scorecard(
            editing_defects={"status": "FAIL",
                             "issues": ["frozen video segment at 1.00s (duration 1.5)",
                                        "flash frame at 2.20s"]})
        category = report["categories"]["cinematic_editing"]
        self.assertTrue(category["measured"])
        self.assertEqual(category["earned_points"], 10.0)
        self.assertIn("editing_defects=2", category["evidence"])

    def test_clean_defect_report_is_full_marks_with_note(self):
        report = production_scorecard.evaluate_production_scorecard(
            editing_defects={"status": "PASS", "issues": []})
        category = report["categories"]["cinematic_editing"]
        self.assertEqual(category["earned_points"], 15)
        self.assertIn("editing_defect_qa=PASS", category["evidence"])

    def test_absent_report_stays_unmeasured(self):
        report = production_scorecard.evaluate_production_scorecard()
        category = report["categories"]["cinematic_editing"]
        self.assertFalse(category["measured"])
