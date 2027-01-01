import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import asset_studio, config, db, projects, studio_backup, timeline


class ThumbnailStudioTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(db, "DB_PATH", self.root / "studio.sqlite"))
        self.enterContext(patch.object(config, "BUILD_DIR", self.root / "build"))
        db.init_db()
        self.project = projects.create_project("Navigation", "Atomic clocks", "shorts", "hinglish")

        def source(_request, output):
            Image.new("RGB", (320, 640), "#305068").save(output / "asset.png")
            return {"filename": "asset.png", "provider": "Openverse", "licence": "CC BY",
                    "page_url": "https://example.org/atomic-clock", "creator": "Fixture photographer"}

        with patch.object(asset_studio, "_invoke", side_effect=source):
            self.background = asset_studio.create_asset(self.project, "openverse", "Atomic clock")

    def save(self, title, **kwargs):
        return asset_studio.save_thumbnail(self.project, self.background, title, style="cinematic",
                                           position="bottom", bold=True, **kwargs)

    def test_keeps_versions_provenance_and_recoverable_jpeg(self):
        original = self.save("GPS और परमाणु घड़ी")
        edited = self.save("How GPS tells time", parent_id=original)
        version = asset_studio.get_asset(self.project, edited)
        self.assertEqual(version["media"]["parent_id"], original)
        self.assertEqual(version["media"]["background_id"], self.background)
        self.assertEqual(version["media"]["background_provider"], "Openverse")
        self.assertEqual(version["media"]["licence"], "CC BY")
        self.assertEqual(version["media"]["page_url"], "https://example.org/atomic-clock")
        for asset_id in (original, edited):
            with Image.open(asset_studio.asset_path(self.project, asset_id)) as image:
                self.assertEqual((image.format, image.size), ("JPEG", (1280, 720)))
                image.load()
        self.assertEqual(asset_studio.get_asset(self.project, original)["prompt"], "GPS और परमाणु घड़ी")
        self.assertEqual(len(asset_studio.list_assets(self.project, provider="thumbnail")), 2)
        self.assertEqual(timeline.validate(self.project, [{"asset_id": edited, "duration": 2}], None, [])
                         ["visuals"][0]["asset_id"], edited)
        archive = self.root / "recovery.zip"
        studio_backup.create_archive(archive)
        studio_backup.restore_archive(archive, self.root / "restored")
        self.assertEqual((self.root / "restored" / "build" / "studio_assets" / f"{edited}.jpg").read_bytes(),
                         asset_studio.asset_path(self.project, edited).read_bytes())

    def test_rejects_cross_project_inputs_and_modified_background(self):
        other = projects.create_project("Other", "Rainbows", "shorts", "english")
        with self.assertRaises(projects.ProjectNotFound):
            asset_studio.save_thumbnail(other, self.background, "Draft", style="minimal", position="top", bold=False)
        with self.assertRaisesRegex(ValueError, "cannot fit"):
            self.save("W" * 120)
        asset_studio.asset_path(self.project, self.background).write_bytes(b"tampered image")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.save("GPS")
        self.assertFalse(asset_studio.list_assets(self.project, provider="thumbnail"))

    def test_dashboard_saves_and_reopens_the_selected_design(self):
        from streamlit.testing.v1 import AppTest

        page = Path(__file__).resolve().parents[1] / "pages" / "10_Thumbnail_Studio.py"
        app = AppTest.from_file(str(page)).run()
        next(field for field in app.text_input if field.label == "Title text").set_value("Atomic time")
        next(button for button in app.button if button.label == "Render and save").click().run()
        self.assertFalse(app.exception)
        saved, = asset_studio.list_assets(self.project, provider="thumbnail")
        self.assertEqual(next(field for field in app.selectbox if field.label == "Edit from").value, saved["id"])
        self.assertTrue(any(item.label == "Download 1280 × 720 JPEG" for item in app.get("download_button")))
