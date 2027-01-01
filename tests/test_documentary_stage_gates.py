import json
import tempfile
import unittest
from pathlib import Path

from core.documentary_stage_gates import audit_documentary_stages


class DocumentaryStageGateTests(unittest.TestCase):
    def _write(self, root, name, value):
        (root / name).write_text(json.dumps(value), encoding="utf-8")

    def _complete_build(self, root):
        self._write(root, "research_verification_report.json", {
            "fact_check_complete": True, "coverage_review_required": False,
            "claims": [{"claim_id": "C1", "traceability_status": "source_text_supported"}],
            "sources": [{"source_id": "S1"}],
        })
        self._write(root, "source_evidence_capture_report.json", {
            "failure_count": 0, "capture_count": 1,
        })
        self._write(root, "documentary_editorial_report.json", {
            "status": "PASS", "measured_runtime_minutes": 22, "blocking_issue_count": 0,
        })
        self._write(root, "visual_review_report.json", {
            "shots": [{"shot_id": "s1", "semantic_screening": {"status": "match"}}],
            "shot_type_counts": {"stock": 2, "diagram": 3, "archival": 1},
            "archival_shot_count": 1, "archival_provenance_complete_count": 1,
        })
        self._write(root, "visual_consistency_report.json", {
            "status": "PASS", "summary": {"fail_count": 0},
        })
        self._write(root, "documentary_audio_contract.json", {
            "status": "PASS", "provider": "chatterbox",
            "naturalness_assessment": "not_automated",
            "human_listening_review_required": True,
        })
        self._write(root, "audio_quality_report.json", {
            "status": "PASS", "provider": "chatterbox",
        })
        self._write(root, "edit_decision_list.json", {
            "qa_report": {"runtime_within_two_percent": True, "runtime_seconds": 1320},
            "missing_asset_requests": [],
        })
        self._write(root, "documentary_finishing_report.json", {
            "status": "PASS", "human_visual_review_required": True,
            "human_audio_visual_sync_review_required": True,
        })
        self._write(root, "quality_report.json", {"status": "PASS"})
        self._write(root, "release_metadata.json", {
            "title": "A documentary", "description": "Sources and credits",
        })

    def test_all_six_stages_pass_only_with_complete_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._complete_build(root)
            report = audit_documentary_stages(root)
            self.assertEqual(report["status"], "PRODUCTION_READY")
            self.assertEqual(report["passed_stage_count"], 6)

    def test_missing_reports_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = audit_documentary_stages(tmp)
            self.assertEqual(report["status"], "EXPERIMENTAL")
            self.assertEqual(report["passed_stage_count"], 0)
            self.assertEqual(len(report["blocked_stages"]), 6)

    def test_pending_claims_and_failed_source_capture_block_research(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._complete_build(root)
            self._write(root, "research_verification_report.json", {
                "fact_check_complete": False, "coverage_review_required": True,
                "claims": [{"claim_id": "C1", "traceability_status": "source_linked_pending_human_review"}],
                "sources": [{"source_id": "S1"}],
            })
            self._write(root, "source_evidence_capture_report.json", {
                "failure_count": 1, "capture_count": 0,
            })
            report = audit_documentary_stages(root)
            research = next(row for row in report["stages"] if row["stage"] == "research")
            self.assertEqual(research["status"], "BLOCKED")
            self.assertTrue(research["issues"])

    def test_generic_stock_dominance_blocks_visual_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._complete_build(root)
            self._write(root, "visual_review_report.json", {
                "shots": [{"shot_id": "s1", "semantic_screening": {"status": "match"}}],
                "shot_type_counts": {"stock": 9, "diagram": 1},
                "archival_shot_count": 0, "archival_provenance_complete_count": 0,
            })
            report = audit_documentary_stages(root)
            visual = next(row for row in report["stages"] if row["stage"] == "visual")
            self.assertEqual(visual["status"], "BLOCKED")
            self.assertTrue(any("stock share" in issue for issue in visual["issues"]))

    def test_missing_or_failed_narration_contract_blocks_audio_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._complete_build(root)
            (root / "documentary_audio_contract.json").unlink()
            report = audit_documentary_stages(root)
            audio = next(row for row in report["stages"] if row["stage"] == "audio")
            self.assertEqual(audio["status"], "BLOCKED")
            self.assertTrue(any("documentary_audio_contract.json" in issue for issue in audio["issues"]))

    def test_review_status_narration_contract_does_not_certify_audio_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._complete_build(root)
            self._write(root, "documentary_audio_contract.json", {
                "status": "REVIEW", "provider": "chatterbox",
                "naturalness_assessment": "not_automated",
                "human_listening_review_required": True,
            })
            report = audit_documentary_stages(root)
            audio = next(row for row in report["stages"] if row["stage"] == "audio")
            self.assertEqual(audio["status"], "BLOCKED")

    def test_edge_or_robotic_voice_blocks_audio_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._complete_build(root)
            self._write(root, "audio_quality_report.json", {
                "status": "PASS", "provider": "edge-tts",
            })
            report = audit_documentary_stages(root)
            audio = next(row for row in report["stages"] if row["stage"] == "audio")
            self.assertEqual(audio["status"], "BLOCKED")

    def test_missing_finishing_report_blocks_edit_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._complete_build(root)
            (root / "documentary_finishing_report.json").unlink()
            report = audit_documentary_stages(root)
            edit = next(row for row in report["stages"] if row["stage"] == "edit")
            self.assertEqual(edit["status"], "BLOCKED")
            self.assertTrue(any("documentary_finishing_report.json" in issue for issue in edit["issues"]))

    def test_failed_finishing_report_blocks_edit_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._complete_build(root)
            self._write(root, "documentary_finishing_report.json", {
                "status": "FAIL", "human_visual_review_required": True,
                "human_audio_visual_sync_review_required": True,
            })
            report = audit_documentary_stages(root)
            edit = next(row for row in report["stages"] if row["stage"] == "edit")
            self.assertEqual(edit["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
