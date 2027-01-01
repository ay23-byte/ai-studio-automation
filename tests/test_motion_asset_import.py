import hashlib
import tempfile
import unittest
from pathlib import Path
from src.motion_asset_import import admit_export, inspiration_reference

class MotionAssetImportTests(unittest.TestCase):
    def test_receipts_and_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.mp4"
            path.write_bytes(b"fixture, not real media")
            record = dict(provider="vecteezy", asset_id="fixture",
                          source_url="https://www.vecteezy.com/video/123",
                          license_reference="test-only", reviewer="fixture",
                          rights_reviewed=True, commercial_use_allowed=True,
                          attribution_required=False, path=path.name,
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(admit_export(record, directory)["status"], "REVIEW")
            for changes in ({"rights_reviewed": False}, {"provider": "pinterest"},
                            {"source_url": "https://vecteezy.com.evil.example"},
                            {"path": "../clip.mp4"}, {"attribution_required": True}):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    admit_export({**record, **changes}, directory)
            for provider, url in (("swishy", "https://swishy.ai/export"),
                                  ("animos", "https://animos.app/export")):
                self.assertEqual(admit_export({**record, "provider": provider,
                                 "source_url": url}, directory)["status"], "REVIEW")
            path.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                admit_export(record, directory)

    def test_inspiration_is_not_renderable(self):
        ref = inspiration_reference("https://www.pinterest.com/pin/123", "muted palette")
        self.assertFalse(ref["renderable"])
        with self.assertRaises(ValueError):
            inspiration_reference("https://pinterest.com.evil.example/pin/123", "notes")
