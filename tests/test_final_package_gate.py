"""Packaging must run only after a finished, probed video exists.

Evidence level: UNIT for the gate, plus a real ffmpeg-generated MP4 for the valid-video path.
Missing ffmpeg is a hard error, never a skip.
"""
from __future__ import annotations

import ast
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from core import edit_rhythm, ffmpeg_utils
from core import production_package as pp

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = {
    "title": "The keeper who never left", "hook": "He stayed 23 days alone", "ending": "loop", "seconds": 18,
    "brief": {"logline": "One keeper, one light, 23 days.", "emotional_payoff": "Quiet awe.",
              "curiosity_gap": "Why did the boat never come?"},
    "hooks_options": [{"spoken": "He stayed 23 days alone.", "on_screen_text": "23 DAYS ALONE",
                       "first_frame": "keeper portrait", "recommended": True}],
    "scenes": [
        {"say": "One man kept this light burning for twenty three days.", "caption": "One man kept the light",
         "accent": "burning", "label": "", "image": "lighthouse keeper portrait", "keywords": ["lighthouse"],
         "sfx": "impact"},
    ],
}


def _make_video(path: Path) -> None:
    ffmpeg_utils.require_tools()  # hard error if missing, never a skip
    subprocess.run([ffmpeg_utils.ffmpeg_bin(), "-v", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc=duration=1:size=320x240:rate=10", "-pix_fmt", "yuv420p", str(path)],
                   check=True, timeout=120)


class FinalPackageGateTests(unittest.TestCase):
    def setUp(self):
        ffmpeg_utils.require_tools()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.build = self.root / "build"

    def tearDown(self):
        self._tmp.cleanup()

    def test_no_video_path_writes_nothing(self):
        self.assertIsNone(pp.write_final_package(self.build, SCRIPT, edit_rhythm.SHORT, None))
        self.assertFalse((self.build / "production_package.json").exists())
        self.assertFalse((self.build / "package_audit.json").exists())

    def test_missing_file_writes_nothing(self):
        self.assertIsNone(pp.write_final_package(self.build, SCRIPT, edit_rhythm.SHORT, self.root / "absent.mp4"))
        self.assertFalse(self.build.exists())

    def test_zero_byte_file_writes_nothing(self):
        empty = self.root / "empty.mp4"
        empty.write_bytes(b"")
        self.assertIsNone(pp.write_final_package(self.build, SCRIPT, edit_rhythm.SHORT, empty))
        self.assertFalse((self.build / "package_audit.json").exists())

    def test_corrupt_file_writes_nothing(self):
        junk = self.root / "junk.mp4"
        junk.write_bytes(b"this is not a video" * 50)
        self.assertIsNone(pp.write_final_package(self.build, SCRIPT, edit_rhythm.SHORT, junk))
        self.assertFalse((self.build / "package_audit.json").exists())

    def test_valid_video_packages_and_audit_sees_the_final_mp4(self):
        video = self.root / "shorts_1.mp4"
        _make_video(video)
        pkg = pp.write_final_package(self.build, SCRIPT, edit_rhythm.SHORT, video)
        self.assertIsNotNone(pkg)
        self.assertTrue((self.build / "production_package.json").is_file())
        audit = json.loads((self.build / "package_audit.json").read_text(encoding="utf-8"))
        self.assertTrue(audit["checks"]["final_mp4"], "audit must see the rendered video")

    def test_pre_render_audit_was_stale_and_post_render_refresh_fixes_it(self):
        # The defect: an audit written before render records final_mp4 as missing.
        pp.write_package(self.build, SCRIPT, edit_rhythm.SHORT)
        stale = json.loads((self.build / "package_audit.json").read_text(encoding="utf-8"))
        self.assertFalse(stale["checks"]["final_mp4"])
        video = self.root / "final.mp4"  # rendered outside the build folder, as the pipeline does
        _make_video(video)
        pp.write_package_audit(self.build)
        still_missing = json.loads((self.build / "package_audit.json").read_text(encoding="utf-8"))
        self.assertFalse(still_missing["checks"]["final_mp4"], "no video path given: must stay honest")
        pp.write_package_audit(self.build, final_video=video)
        refreshed = json.loads((self.build / "package_audit.json").read_text(encoding="utf-8"))
        self.assertTrue(refreshed["checks"]["final_mp4"])

    def test_post_render_manifest_captures_the_style_bible(self):
        # Moved from the pre-render write: the style-bible digest must still reach the manifest.
        self.build.mkdir(parents=True)
        (self.build / "visual_style_bible.json").write_text('{"theme_id": "editorial_newsroom"}', encoding="utf-8")
        video = self.root / "shorts_2.mp4"
        _make_video(video)
        pp.write_final_package(self.build, SCRIPT, edit_rhythm.SHORT, video)
        repro = json.loads((self.build / "reproducibility_manifest.json").read_text(encoding="utf-8"))
        self.assertIn("visual_style_bible.json", repro["artifact_sha256"])


class PipelineWiringTests(unittest.TestCase):
    """The pipeline must not package before render, and must use the gate after render."""

    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse((ROOT / "core" / "pipeline.py").read_text(encoding="utf-8"))

    def _calls(self, name):
        found = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call):
                func = node.func
                target = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                if target == name:
                    found.append(node)
        return found

    def test_no_direct_pre_render_write_package(self):
        self.assertEqual(self._calls("write_package"), [], "pipeline must not call write_package directly")

    def test_both_builders_use_the_post_render_gate(self):
        gates = self._calls("write_final_package")
        self.assertEqual(len(gates), 2, "build_shorts and build_longform each need one gated package call")
        kinds = {ast.unparse(node.args[2]) for node in gates}
        self.assertEqual(kinds, {"edit_rhythm.SHORT", "edit_rhythm.DOCUMENTARY"})
        for node in gates:
            self.assertEqual(ast.unparse(node.args[3]), "out", "package must be gated on the rendered file")


if __name__ == "__main__":
    unittest.main()
