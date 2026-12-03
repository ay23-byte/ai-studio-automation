import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import asset_studio, config, db, ffmpeg_utils, projects, timeline, timeline_preview

HAVE_FFMPEG = all(ffmpeg_utils.tools_available().values())


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(db, "DB_PATH", self.root / "studio.sqlite"))
        self.enterContext(patch.object(config, "BUILD_DIR", self.root / "build"))
        db.init_db()
        self.project = projects.create_project("Physics Short", "Transformers", "shorts", "english")
        self.first = self.image("First", "#283561")
        self.second = self.image("Second", "#cb8329")

    def image(self, title, color):
        def fixture(_request, output):
            Image.new("RGB", (240, 320), color).save(output / "asset.png")
            return {"filename": "asset.png", "provider": "Openverse"}

        with patch.object(asset_studio, "_invoke", side_effect=fixture):
            return asset_studio.create_asset(self.project, "openverse", title)

    def narration(self):
        def fixture(_request, directory):
            with wave.open(str(directory / "voice.wav"), "wb") as media:
                media.setparams((1, 2, 8000, 8000, "NONE", ""))
                media.writeframes(b"\x00\x40\x00\xc0" * 4000)
            return {"filename": "voice.wav", "provider": "edge"}

        with patch.object(asset_studio, "_invoke", side_effect=fixture):
            return asset_studio.create_asset(self.project, "edge", "First narration line")

    def test_versioned_edits_preserve_order_and_block_stale_writes(self):
        first = timeline.save(self.project, None, [{"asset_id": self.first, "duration": 1}], None, [])
        second = timeline.save(self.project, first, [{"asset_id": self.second, "duration": 2}], None, [])
        self.assertEqual(timeline.get_version(self.project, first)["timeline"]["visuals"][0]["asset_id"], self.first)
        self.assertEqual(timeline.get_version(self.project, second)["timeline"]["total_frames"], 60)
        with self.assertRaises(timeline.TimelineConflict):
            timeline.save(self.project, first, [{"asset_id": self.first, "duration": 1}], None, [])

    def test_prevents_cross_project_assets_and_invalid_timing(self):
        other = projects.create_project("Other project", "Fields", "shorts", "english")
        clips = [{"asset_id": self.first, "duration": 2}]
        version = timeline.save(self.project, None, clips, None, [])
        with self.assertRaises(projects.ProjectNotFound):
            timeline.get_version(other, version)
        with self.assertRaises(projects.ProjectNotFound):
            timeline.save(other, None, clips, None, [])
        with self.assertRaisesRegex(ValueError, "overlap"):
            timeline.validate(self.project, clips, None, [
                {"start": 0, "end": 1.5, "text": "First"}, {"start": 1, "end": 2, "text": "Second"},
            ])
        with self.assertRaisesRegex(ValueError, "start at zero"):
            timeline.validate(self.project, [{"asset_id": self.first, "start": 0.5, "duration": 1}], None, [])

    @unittest.skipUnless(HAVE_FFMPEG, "FFmpeg is required")
    def test_export_real_trimmed_video_narration_captions_and_visual_reuse(self):
        if not ffmpeg_utils.has_filter("subtitles"):
            self.skipTest("FFmpeg was built without libass")
        path = self.root / "stock.mp4"
        ffmpeg_utils.run([ffmpeg_utils.ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi",
                          "-i", "color=c=navy:size=320x240:rate=30", "-t", "1",
                          "-c:v", "libx264", "-pix_fmt", "yuv420p", path], timeout=20)

        def fixture(_request, output):
            shutil.copyfile(path, output / "asset.mp4")
            return {"filename": "asset.mp4", "provider": "fixture stock"}

        with patch.object(asset_studio, "_invoke", side_effect=fixture):
            stock = asset_studio.create_asset(self.project, "footage", "Transformer close-up")

        clips = [{"asset_id": self.first, "duration": 0.5}, {"asset_id": stock, "start": 0.25, "duration": 0.5}]
        audio = {"asset_id": self.narration(), "offset": 0.2, "volume": 0.7}
        first = timeline.save(self.project, None, clips, audio, [{"start": 0.1, "end": 0.5, "text": "Current"}])
        initial = timeline_preview.render_preview(self.project, first)
        self.assertEqual(initial["segments_reused"], 0)
        probe = ffmpeg_utils.probe_streams(initial["path"])
        self.assertEqual((probe["width"], probe["height"]), (720, 1280))
        self.assertTrue(probe["has_audio"])
        self.assertAlmostEqual(probe["duration_seconds"], 1, delta=0.04)

        second = timeline.save(self.project, first, clips, audio, [{"start": 0.1, "end": 0.5, "text": "Magnetism"}])
        revised = timeline_preview.render_preview(self.project, second)
        self.assertEqual(revised["segments_reused"], 2)
        self.assertNotEqual(initial["path"].read_bytes(), revised["path"].read_bytes())
        asset_studio.asset_path(self.project, stock).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed on disk"):
            timeline_preview.render_preview(self.project, second)

    def test_v8_upgrade_preserves_asset_library(self):
        with db.transaction() as conn:
            conn.execute("DROP TABLE timeline_versions")
            conn.execute("UPDATE schema_meta SET value='8' WHERE key='schema_version'")
        db.init_db()
        self.assertEqual(asset_studio.get_asset(self.project, self.first)["status"], "completed")
        backup, = (self.root / "backups").glob("*.sqlite")
        self.assertGreater(backup.stat().st_size, 0)
        self.assertEqual(timeline.list_versions(self.project), [])

    def test_streamlit_creates_saved_timeline(self):
        from streamlit.testing.v1 import AppTest

        page = Path(__file__).resolve().parents[1] / "pages" / "8_Timeline.py"
        app = AppTest.from_file(str(page)).run()
        next(button for button in app.button if button.label == "Save timeline version").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(timeline.list_versions(self.project)), 1)
