"""Failure summary for a rendered job blocked by independent scene QA."""
import json
from pathlib import Path
from unittest.mock import patch

from core import run_report


def test_recovery_blockers_are_structured_and_actionable(tmp_path: Path) -> None:
    job = tmp_path / "job_7"
    job.mkdir()
    blockers = [{"class": "sync_defect", "gate": "technical_container", "attempts": 1,
                 "detail": "no scene list or no measured duration", "stage": "assembly"},
                {"class": "verification_gap", "gate": "artifact_binding", "attempts": 0,
                 "detail": "independent QA could not evaluate the mandatory gate"}]
    (job / "recovery_report.json").write_text(json.dumps({"remaining_blockers": blockers}))
    row = {"id": 7, "status": "done", "format": "news_short", "script_json": "{}"}
    with patch.object(run_report, "find_job", return_value=row), patch.object(run_report, "_recent_alerts", return_value=[]):
        report = run_report.collect("daily_news", job_status="failure", build_root=tmp_path)
    assert "no scene list or no measured duration" in report["failure_reason"]
    assert "artifact_binding" in report["failure_reason"]
    assert report["failure_category"] == "technical_qa"
    assert report["failure_report"]["failed_stage"] == "repair"
    assert report["failure_report"]["recoverable"] is False
