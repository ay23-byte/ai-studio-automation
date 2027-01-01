"""Check the visible review state through the authenticated Streamlit entry point."""
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core import db


class DashboardReviewStateTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(db, "DB_PATH", self.root / "jobs.sqlite"))
        self.enterContext(patch.dict(os.environ, {"STUDIO_DASHBOARD_PASSWORD": secrets.token_urlsafe()}))
        db.init_db()

    def render(self, quality: str, *, local: bool) -> AppTest:
        path = self.root / "clip.mp4"
        if local:
            path.write_bytes(b"fixture")
        with db.transaction() as conn:
            conn.execute("INSERT INTO videos(title,format,status,video_path,quality_status,approved) "
                         "VALUES('Example','shorts','done',?,?,1)", (str(path), quality))
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "dashboard.py")).run(timeout=15)
        app.text_input[0].input(os.environ["STUDIO_DASHBOARD_PASSWORD"])
        app.button[0].click().run(timeout=15)
        self.assertFalse(app.exception)
        return app

    def test_qa_failure_overrides_old_approval(self) -> None:
        app = self.render("FAIL", local=True)
        self.assertIn("**State:** Blocked by QA", [m.value for m in app.markdown])
        self.assertEqual(db.dashboard_counts()["approved"], 0)
        self.assertFalse(any(b.label.startswith("Upload") for b in app.button))

    def test_missing_preview_is_explicit(self) -> None:
        app = self.render("PASS", local=False)
        self.assertIn("**State:** Local video unavailable", [m.value for m in app.markdown])
        self.assertFalse(any(b.label.startswith("Upload") for b in app.button))
