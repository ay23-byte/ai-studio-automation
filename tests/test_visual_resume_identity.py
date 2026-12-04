"""Resumed visual evidence must describe the same media, not old filenames."""
import json
import tempfile
import unittest
from pathlib import Path

from core.asset_manifest import write_shorts_asset_manifest
from core.jobs import Checkpoint
from core.pipeline import (_checkpoint_visual_files, _new_visual_attempt_dir,
                           _resume_documentary_beat)


class VisualResumeIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.checkpoint = Checkpoint(42, self.root, mirror_to_db=False)
        self.first = self.root / "visuals" / "first.mp4"
        self.second = self.root / "visuals" / "second.mp4"
        self.first.parent.mkdir()
        self.first.write_bytes(b"first" * 400)
        self.second.write_bytes(b"second" * 400)
        Path(str(self.first) + ".source.json").write_text('{"provider":"first"}')
        Path(str(self.second) + ".source.json").write_text('{"provider":"second"}')
        self.shot = {"_start": 5.0, "_dur": 30.0, "title": "Chapter", "narration": "A narration."}
        self.result = {"parts": [
            {"media": {"type": "video", "path": str(self.first)}, "offset": 0.0, "duration": 15.0,
             "beat_part": 1, "beat_parts": 2},
            {"media": {"type": "video", "path": str(self.second)}, "offset": 15.0, "duration": 15.0,
             "beat_part": 2, "beat_parts": 2},
        ], "fallback_card": False}
        files = _checkpoint_visual_files(self.first, self.root) + _checkpoint_visual_files(self.second, self.root)
        self.checkpoint.mark("visual", "done", input_hash="same", result=self.result, files=files)

    def resume(self, result=None, signature="same"):
        return _resume_documentary_beat(self.checkpoint, "visual", signature, self.shot,
                                        self.result if result is None else result)

    def test_restores_all_exact_parts_and_timeline(self):
        shots = self.resume()
        self.assertEqual([item["_media"]["path"] for item in shots], [str(self.first), str(self.second)])
        self.assertEqual([item["_start"] for item in shots], [5.0, 20.0])
        self.assertEqual([item["_dur"] for item in shots], [15.0, 15.0])
        self.assertEqual(shots[1]["title"], "")

    def test_changed_or_missing_second_part_or_provenance_forces_new_attempt(self):
        self.second.write_bytes(b"changed" * 400)
        self.assertIsNone(self.resume())
        self.second.write_bytes(b"second" * 400)
        sidecar = Path(str(self.second) + ".source.json")
        sidecar.write_text('{"provider":"other"}')
        self.assertIsNone(self.resume())
        sidecar.unlink()
        self.assertIsNone(self.resume())
        self.second.unlink()
        self.assertIsNone(self.resume())

    def test_bad_durations_legacy_result_and_changed_signature_do_not_resume(self):
        self.assertIsNone(self.resume({"path": str(self.first), "type": "video"}))
        self.assertIsNone(self.resume(signature="different"))
        result = json.loads(json.dumps(self.result))
        result["parts"][1]["duration"] = float("nan")
        self.assertIsNone(self.resume(result))
        result["parts"][1]["duration"] = 15.0
        result["parts"][1]["offset"] = 14.0
        self.assertIsNone(self.resume(result))

    def test_rehashed_but_invalid_part_timing_is_still_rejected(self):
        result = json.loads(json.dumps(self.result))
        result["parts"][1]["offset"] = 14.0
        files = _checkpoint_visual_files(self.first, self.root) + _checkpoint_visual_files(self.second, self.root)
        self.checkpoint.mark("visual", "done", input_hash="same", result=result, files=files)
        self.assertIsNone(self.resume(result))

    def test_escaping_media_and_symlinked_sidecars_are_rejected(self):
        with tempfile.TemporaryDirectory() as external_dir:
            external = Path(external_dir) / "outside.mp4"
            external.write_bytes(b"x" * 2000)
            result = json.loads(json.dumps(self.result))
            result["parts"][0]["media"]["path"] = str(external)
            self.assertIsNone(self.resume(result))
            sidecar = Path(str(self.first) + ".source.json")
            sidecar.unlink()
            sidecar.symlink_to(external)
            self.assertIsNone(self.resume())
            with self.assertRaises(ValueError):
                _checkpoint_visual_files(self.first, self.root)

    def test_fresh_attempt_directory_never_inherits_prior_sidecar(self):
        first = _new_visual_attempt_dir(self.root, "scene-")
        (first / "image.jpg.source.json").write_text('{"provider":"stale"}')
        second = _new_visual_attempt_dir(self.root, "scene-")
        self.assertNotEqual(first, second)
        self.assertFalse((second / "image.jpg.source.json").exists())

    def test_short_manifest_records_exact_relative_path_and_refuses_external_media(self):
        manifest = write_shorts_asset_manifest(self.root, [{}], [{"type": "video", "path": str(self.first)}])
        self.assertEqual(manifest["assets"][0]["file"], "visuals/first.mp4")
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / "outside.jpg"
            outside.write_bytes(b"outside")
            with self.assertRaisesRegex(ValueError, "inside"):
                write_shorts_asset_manifest(self.root, [{}], [{"type": "image", "path": str(outside)}])


if __name__ == "__main__":
    unittest.main()
