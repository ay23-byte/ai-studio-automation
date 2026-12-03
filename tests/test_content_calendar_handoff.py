"""Exercise the Streamlit approval-to-schedule handoff without YouTube access.

The API's actual snapshot/locking checks are tested separately in
``test_public_release_approval.py``. These tests verify what the UI calls.
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

PAGE = Path(__file__).resolve().parents[1] / "pages" / "3_Content_Calendar.py"


class CalendarHandoffTests(unittest.TestCase):
    def setUp(self):
        self.when = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0)
        self.row = {"id": 12, "title": "A reviewed video", "approved": 1, "youtube_id": "yt-12",
                    "planned_publish_at": self.when.isoformat(), "scheduled_at": None}
        self.prepared = {"snapshot_sha256": "a" * 64, "snapshot": {
            "job_id": 12, "youtube_id": "yt-12", "channel_id": "UC-test", "video_sha256": "b" * 64,
            "publish_at_utc": self.when.isoformat(), "metadata": {"title": "A reviewed video"},
            "contains_synthetic": None}}
        self.patches = [patch("core.db.list_videos", return_value=[self.row]),
                        patch("core.db.update_video"),
                        patch("core.public_release.prepare", return_value=self.prepared),
                        patch("core.public_release.approve"), patch("core.uploader.schedule_video")]
        self.list_videos, self.update, self.prepare, self.approve, self.schedule = [p.start() for p in self.patches]
        for item in self.patches:
            self.addCleanup(item.stop)
        self.at = AppTest.from_file(str(PAGE), default_timeout=10).run()
        self.assertFalse(self.at.exception)

    def button(self, label):
        return next(item for item in self.at.button if item.label == label)

    def inspect_and_fill(self):
        self.button("Inspect exact video and YouTube metadata").click().run()
        self.assertFalse(self.at.exception)
        self.prepare.assert_called_once_with(12, self.when)
        self.assertTrue(self.button("Approve and schedule this video").disabled)
        self.approve.assert_not_called()
        self.schedule.assert_not_called()
        self.at.text_input(key="public_reviewer_12").set_value("Reviewer")
        self.at.text_area(key="public_notes_12").set_value("I reviewed the entire video and its current metadata.")
        self.at.checkbox(key="public_confirm_12").check().run()
        self.assertFalse(self.at.exception)
        self.assertFalse(self.button("Approve and schedule this video").disabled)

    def test_confirmation_records_the_snapshot_before_scheduling(self):
        self.inspect_and_fill()
        order = Mock()
        order.attach_mock(self.approve, "approve")
        order.attach_mock(self.schedule, "schedule")
        self.button("Approve and schedule this video").click().run()
        self.assertFalse(self.at.exception)
        self.assertEqual([call[0] for call in order.mock_calls], ["approve", "schedule"])
        self.approve.assert_called_once_with(12, self.when, "a" * 64, reviewer="Reviewer",
                                             notes="I reviewed the entire video and its current metadata.")
        self.schedule.assert_called_once_with("yt-12", self.when, job_id=12)
        self.update.assert_called_once_with(12, status="scheduled", scheduled_at=self.when.isoformat(),
                                            privacy_status="private")
        self.assertTrue(any("confirmed" in item.value.lower() for item in self.at.success))

    def test_failed_approval_never_calls_schedule(self):
        self.inspect_and_fill()
        self.approve.side_effect = RuntimeError("The inspected snapshot changed")
        self.button("Approve and schedule this video").click().run()
        self.assertFalse(self.at.exception)
        self.schedule.assert_not_called()
        self.update.assert_not_called()
        self.assertTrue(any("snapshot changed" in item.value for item in self.at.error))


if __name__ == "__main__":
    unittest.main()
