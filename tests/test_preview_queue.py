import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import asset_studio, config, db, ffmpeg_utils, preview_queue, projects, timeline, timeline_preview


class PreviewQueueTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(db, "DB_PATH", root / "studio.sqlite"))
        self.enterContext(patch.object(config, "BUILD_DIR", root / "build"))
        db.init_db()
        self.project = projects.create_project("Physics Short", "Fields", "shorts", "english")

        def fixture(_request, output):
            Image.new("RGB", (240, 320)).save(output / "asset.png")
            return {"filename": "asset.png", "provider": "Fixture"}

        with patch.object(asset_studio, "_invoke", side_effect=fixture):
            asset = asset_studio.create_asset(self.project, "openverse", "Magnetic field")
        self.version = timeline.save(self.project, None, [{"asset_id": asset, "duration": 0.5}], None, [])

    def test_deduplication_parallel_claims_and_project_scope(self):
        with ThreadPoolExecutor(max_workers=2) as workers:
            ids = list(workers.map(lambda _: preview_queue.enqueue(self.project, self.version), range(2)))
            claims = list(workers.map(lambda _: preview_queue.claim(), range(2)))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(sum(job is not None for job in claims), 1)
        other = projects.create_project("Other project", "Physics", "shorts", "english")
        with self.assertRaises(projects.ProjectNotFound):
            preview_queue.cancel(other, ids[0])
        with self.assertRaises(projects.ProjectNotFound):
            preview_queue.latest(other, self.version)

    def test_stale_worker_cannot_publish_and_restart_reclaims(self):
        job_id = preview_queue.enqueue(self.project, self.version)
        old = preview_queue.claim()
        with patch.object(preview_queue.time, "time", return_value=preview_queue.time.time() + preview_queue.LEASE_SECONDS + 1):
            new = preview_queue.claim()
            with self.assertRaises(preview_queue.LeaseLost):
                preview_queue._update(old, message="Stale")
        self.assertEqual(new["id"], job_id)
        self.assertNotEqual(old["token"], new["token"])
        job = preview_queue.latest(self.project, self.version)
        self.assertEqual(job["attempts"], 2)
        self.assertTrue(any("interrupted" in event["message"] for event in job["events"]))

    def test_running_cancellation_stops_before_final_output(self):
        job_id = preview_queue.enqueue(self.project, self.version)

        def fake(project_id, _version, *, checkpoint, publish):
            checkpoint("Started")
            preview_queue.cancel(project_id, job_id)
            publish(Path("uncommitted.mp4"), Path("preview.mp4"))

        with patch.object(timeline_preview, "render_preview", side_effect=fake), patch.object(preview_queue.os, "replace") as move:
            preview_queue.run_one()
            move.assert_not_called()
        self.assertEqual(preview_queue.latest(self.project, self.version)["status"], "cancelled")

    def test_interrupted_job_stops_retrying_at_attempt_limit(self):
        preview_queue.enqueue(self.project, self.version)
        previous = preview_queue.time.time()
        for attempt in range(preview_queue.MAX_ATTEMPTS):
            now = previous + attempt * (preview_queue.LEASE_SECONDS + 1)
            with patch.object(preview_queue.time, "time", return_value=now):
                self.assertIsNotNone(preview_queue.claim())
        with patch.object(preview_queue.time, "time", return_value=now + preview_queue.LEASE_SECONDS + 1):
            self.assertIsNone(preview_queue.claim())
        self.assertEqual(preview_queue.latest(self.project, self.version)["status"], "failed")

    def test_queued_cancellation_and_manual_retry(self):
        job_id = preview_queue.enqueue(self.project, self.version)
        preview_queue.cancel(self.project, job_id)
        self.assertIsNone(preview_queue.claim())
        retry = preview_queue.enqueue(self.project, self.version)
        self.assertNotEqual(retry, job_id)

    @unittest.skipUnless(all(ffmpeg_utils.tools_available().values()), "FFmpeg and FFprobe are required")
    def test_worker_creates_real_preview_and_records_completed_checkpoint(self):
        job_id = preview_queue.enqueue(self.project, self.version)
        self.assertEqual(preview_queue.run_one(), job_id)
        job = preview_queue.latest(self.project, self.version)
        self.assertEqual(job["status"], "completed")
        preview = timeline_preview.get_preview(self.project, self.version)
        self.assertTrue(ffmpeg_utils.probe_streams(preview)["has_video"])
        self.assertEqual(job["events"][-1]["message"], "Preview checked and ready")

    def test_timeline_page_can_queue_and_cancel_preview(self):
        from streamlit.testing.v1 import AppTest

        page = Path(__file__).resolve().parents[1] / "pages" / "8_Timeline.py"
        app = AppTest.from_file(str(page)).run()
        next(button for button in app.button if button.label == "Queue preview").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(preview_queue.latest(self.project, self.version)["status"], "queued")
        next(button for button in app.button if button.label == "Cancel preview").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(preview_queue.latest(self.project, self.version)["status"], "cancelled")
