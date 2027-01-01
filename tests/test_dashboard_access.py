"""The Streamlit entry point must not load jobs until the user logs in."""
import os
from pathlib import Path
import secrets
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from core import db

ROOT = Path(__file__).resolve().parents[1]


class DashboardTests(unittest.TestCase):
    def test_loopback_default(self) -> None:
        settings = tomllib.loads((ROOT / ".streamlit/config.toml").read_text())
        self.assertEqual(settings["server"]["address"], "127.0.0.1")

    def test_unauthenticated_sessions_never_read_jobs(self) -> None:
        with patch.dict(os.environ, {"STUDIO_DASHBOARD_PASSWORD": ""}), \
                patch.object(db, "list_videos", return_value=[]) as jobs:
            app = AppTest.from_file(str(ROOT / "dashboard.py")).run(timeout=15)
            jobs.assert_not_called()
            self.assertFalse(app.exception)
            self.assertTrue(app.error)

    def test_password_and_rotation(self) -> None:
        with patch.dict(os.environ, {"STUDIO_DASHBOARD_PASSWORD": secrets.token_urlsafe()}), \
                patch.object(db, "list_videos", return_value=[]) as jobs:
            app = AppTest.from_file(str(ROOT / "dashboard.py")).run(timeout=15)
            app.text_input[0].input(secrets.token_urlsafe())
            app.button[0].click().run()
            jobs.assert_not_called()
            self.assertTrue(app.error)
            app.session_state["_retry_after"] = 0  # simulate the cooldown elapsing
            app.text_input[0].input(os.environ["STUDIO_DASHBOARD_PASSWORD"])
            app.button[0].click().run()
            jobs.assert_called()
            self.assertFalse(app.exception)
            jobs.reset_mock()
            os.environ["STUDIO_DASHBOARD_PASSWORD"] = secrets.token_urlsafe()
            app.run()
            jobs.assert_not_called()

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(db, "DB_PATH", Path(tmp.name) / "test.sqlite"))
        db.init_db()

    def test_counts_cover_every_page_and_exclude_failed_or_building_jobs(self) -> None:
        with db.transaction() as conn:
            conn.executemany("INSERT INTO videos(title,format,status,video_path) VALUES(?,?,?,?)",
                             [("item", "shorts", "done", "clip.mp4")] * 205)
            conn.execute("UPDATE videos SET status='failed' WHERE id=1")
            conn.execute("UPDATE videos SET status='building' WHERE id=2")
            conn.execute("UPDATE videos SET approved=1 WHERE id=3")
            conn.execute("UPDATE videos SET youtube_id='remote', approved=1 WHERE id=4")
        counts = db.dashboard_counts()
        self.assertEqual((counts["total"], counts["awaiting"], counts["approved"], counts["uploaded"]),
                         (205, 201, 1, 1))
        self.assertEqual(len(db.list_videos(limit=200, offset=200)), 5)
