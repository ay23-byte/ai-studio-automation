import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import asset_studio, config, db, ffmpeg_utils, projects, studio_backup, timeline, timeline_preview


class StudioBackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.database = self.root / "live" / "studio.sqlite"
        self.build = self.root / "live" / "build"
        self.enterContext(patch.object(db, "DB_PATH", self.database))
        self.enterContext(patch.object(config, "BUILD_DIR", self.build))
        db.init_db()
        self.project = projects.create_project("Physics Short", "Fields", "shorts", "english")

        def fixture(_request, output):
            Image.new("RGB", (240, 320), "navy").save(output / "asset.png")
            return {"filename": "asset.png", "provider": "Fixture"}

        with patch.object(asset_studio, "_invoke", side_effect=fixture):
            self.asset = asset_studio.create_asset(self.project, "openverse", "Magnetic field")
        self.version = timeline.save(self.project, None, [{"asset_id": self.asset, "duration": 0.5}], None, [])
        self.archive = self.root / "recovery.zip"

    def test_restore_opens_database_and_linked_asset_without_changing_live_state(self):
        media = asset_studio.asset_path(self.project, self.asset).read_bytes()
        (self.build / ".env").write_text("test-secret")
        studio_backup.create_archive(self.archive)
        self.assertEqual(studio_backup.verify_archive(self.archive)["assets"], 1)
        destination = self.root / "restored"
        studio_backup.restore_archive(self.archive, destination)
        projects.update_project(self.project, "Live edit", "Fields", "english")
        with (patch.object(db, "DB_PATH", destination / "db/studio.sqlite"),
              patch.object(config, "BUILD_DIR", destination / "build")):
            self.assertEqual(projects.get_project(self.project)["title"], "Physics Short")
            self.assertEqual(timeline.get_version(self.project, self.version)["timeline"]["visuals"][0]["asset_id"],
                             self.asset)
            self.assertEqual(asset_studio.asset_path(self.project, self.asset).read_bytes(), media)
        self.assertEqual(projects.get_project(self.project)["title"], "Live edit")
        self.assertFalse((destination / "build/.env").exists())

    @unittest.skipUnless(all(ffmpeg_utils.tools_available().values()), "FFmpeg and FFprobe are required")
    def test_restored_timeline_preview_remains_playable(self):
        original = timeline_preview.render_preview(self.project, self.version)["path"]
        studio_backup.create_archive(self.archive)
        target = self.root / "restored"
        receipt = studio_backup.restore_archive(self.archive, target)
        restored = target / "build" / original.relative_to(self.build)
        self.assertEqual(receipt["previews"], 1)
        self.assertEqual(original.read_bytes(), restored.read_bytes())
        self.assertTrue(ffmpeg_utils.probe_streams(restored)["has_video"])

    def test_backup_and_restore_never_replace_existing_paths(self):
        studio_backup.create_archive(self.archive)
        original = self.archive.read_bytes()
        with self.assertRaises(FileExistsError):
            studio_backup.create_archive(self.archive)
        self.assertEqual(self.archive.read_bytes(), original)
        with self.assertRaises(FileExistsError):
            studio_backup.restore_archive(self.archive, self.database.parent)

    def test_changed_asset_prevents_publishing_a_partial_backup(self):
        asset_studio.asset_path(self.project, self.asset).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum changed"):
            studio_backup.create_archive(self.archive)
        self.assertFalse(self.archive.exists())

    def test_restore_rejects_unregistered_entry_without_creating_destination(self):
        studio_backup.create_archive(self.archive)
        with zipfile.ZipFile(self.archive) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(files.pop("manifest.json"))
        content = b"unregistered"
        files["build/extra.txt"] = content
        manifest["files"]["build/extra.txt"] = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        files["manifest.json"] = json.dumps(manifest).encode()
        with zipfile.ZipFile(self.archive, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        destination = self.root / "blocked"
        with self.assertRaisesRegex(ValueError, "unsupported workspace path"):
            studio_backup.restore_archive(self.archive, destination)
        self.assertFalse(destination.exists())

    def test_modified_archive_fails_checksum_before_restore(self):
        studio_backup.create_archive(self.archive)
        with zipfile.ZipFile(self.archive) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
        media_name = next(name for name in files if name.startswith("build/"))
        files[media_name] = b"X" + files[media_name][1:]
        with zipfile.ZipFile(self.archive, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        with self.assertRaisesRegex(ValueError, "checksum"):
            studio_backup.verify_archive(self.archive)
