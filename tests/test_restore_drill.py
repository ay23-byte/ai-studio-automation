"""An isolated restore drill: verify what a recovery archive can actually recover.

The drill reads only the archive and a fresh destination. These tests prove the
reporting and refusal behaviour on local fixtures; they do not prove off-site
retention, encryption, credential recovery or disaster recovery.
"""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import asset_studio, config, db, ffmpeg_utils, projects, studio_backup, timeline, timeline_preview
from scripts.restore_drill import main, run_drill


class RestoreDrillTests(unittest.TestCase):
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
        studio_backup.create_archive(self.archive)
        self.report_path = self.root / "drill.json"

    def drill(self, destination="restored"):
        return run_drill(self.archive, self.root / destination, report_path=self.report_path)

    def test_drill_restores_verifies_and_leaves_the_live_workspace_alone(self):
        live_database = self.database.read_bytes()
        live_asset = asset_studio.asset_path(self.project, self.asset).read_bytes()
        report = self.drill()
        self.assertEqual(report["status"], "PASS", report["checks"])
        self.assertEqual({item["status"] for item in report["checks"]}, {"PASS"})
        self.assertFalse(report["live_state_touched"])
        self.assertEqual(report["row_counts"]["studio_projects"], 1)
        self.assertEqual(report["row_counts"]["project_assets"], 1)
        self.assertEqual(report["row_counts"]["timeline_versions"], 1)
        self.assertEqual(report["receipt"]["assets"], 1)
        self.assertEqual(self.database.read_bytes(), live_database)
        self.assertEqual(asset_studio.asset_path(self.project, self.asset).read_bytes(), live_asset)
        restored = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(restored["status"], "PASS")
        self.assertIn("does not verify the live installation", restored["notice"])

    def test_existing_destination_is_refused_without_touching_it(self):
        destination = self.root / "existing"
        destination.mkdir()
        (destination / "keep.txt").write_text("mine")
        with self.assertRaises(FileExistsError):
            run_drill(self.archive, destination)
        self.assertEqual(sorted(path.name for path in destination.iterdir()), ["keep.txt"])

    def test_tampered_archive_fails_before_a_destination_appears(self):
        damaged = self.root / "damaged.zip"
        with zipfile.ZipFile(self.archive) as source, zipfile.ZipFile(damaged, "w") as target:
            for entry in source.infolist():
                data = source.read(entry.filename)
                target.writestr(entry, data[:-1] + bytes([data[-1] ^ 0xFF]) if entry.filename.endswith(".sqlite")
                                else data)
        with self.assertRaisesRegex(ValueError, "checksum"):
            run_drill(damaged, self.root / "restored")
        self.assertFalse((self.root / "restored").exists())

    def test_missing_ffprobe_is_incomplete_not_a_pass(self):
        preview = self.build / "timeline_previews" / str(self.project) / f"draft-{self.version}.mp4"
        preview.parent.mkdir(parents=True)
        preview.write_bytes(b"fixture preview, not encoded media")
        archive = self.root / "with-preview.zip"
        studio_backup.create_archive(archive)
        with patch.object(ffmpeg_utils, "tools_available", return_value={"ffmpeg": True, "ffprobe": False}):
            report = run_drill(archive, self.root / "restored")
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual([item["status"] for item in report["checks"] if item["check"] == "preview_probe"],
                         ["INCOMPLETE"])

    def test_cli_exit_codes_distinguish_pass_incomplete_and_failure(self):
        self.assertEqual(main(["--archive", str(self.archive), "--destination", str(self.root / "ok"),
                               "--report", str(self.report_path)]), 0)
        preview = self.build / "timeline_previews" / str(self.project) / f"draft-{self.version}.mp4"
        preview.parent.mkdir(parents=True)
        preview.write_bytes(b"fixture preview, not encoded media")
        archive = self.root / "with-preview.zip"
        studio_backup.create_archive(archive)
        with patch.object(ffmpeg_utils, "tools_available", return_value={"ffmpeg": True, "ffprobe": False}):
            self.assertEqual(main(["--archive", str(archive), "--destination", str(self.root / "partial")]), 2)
        self.assertEqual(main(["--archive", str(archive), "--destination", str(self.root / "ok")]), 1)

    @unittest.skipUnless(all(ffmpeg_utils.tools_available().values()), "FFmpeg and FFprobe are required")
    def test_restored_preview_is_probed_playable(self):
        original = timeline_preview.render_preview(self.project, self.version)["path"]
        archive = self.root / "with-preview.zip"
        studio_backup.create_archive(archive)
        report = run_drill(archive, self.root / "restored", report_path=self.report_path)
        self.assertEqual(report["status"], "PASS", report["checks"])
        probe = [item for item in report["checks"] if item["check"] == "preview_probe"][0]
        self.assertEqual(probe["status"], "PASS")
        self.assertEqual(probe["detail"], "1 playable preview(s)")
        self.assertTrue((self.root / "restored" / "build" / original.relative_to(self.build)).is_file())


if __name__ == "__main__":
    unittest.main()
