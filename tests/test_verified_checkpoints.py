"""Checkpoint reuse must verify content, not merely nonempty output paths."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.jobs import Checkpoint
from core.pipeline import _checkpoint_visual_files


class VerifiedCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.checkpoint = Checkpoint(42, self.root, mirror_to_db=False)
        self.media = self.root / "nested" / "picture.jpg"
        self.media.parent.mkdir()
        self.calls = 0

    def acquire(self):
        self.calls += 1
        self.media.write_bytes(b"original-bytes")
        return {"path": str(self.media), "type": "image"}

    def run_visual(self, checkpoint=None):
        return (checkpoint or self.checkpoint).run(
            "visual", self.acquire, input_hash="same",
            files_from_result=lambda result: _checkpoint_visual_files(result["path"]))

    def test_nested_result_path_is_hashed_and_reused_across_process_instances(self):
        original = self.run_visual()
        again = self.run_visual(Checkpoint(42, self.root, mirror_to_db=False))
        self.assertEqual(original, again)
        self.assertEqual(self.calls, 1)
        record = self.checkpoint.get("visual")
        self.assertIn(str(self.media.resolve()), record["file_sha256"])
        self.assertTrue(self.checkpoint.is_done("visual", "same", [self.media]))

    def test_same_size_media_modification_forces_reacquisition(self):
        self.run_visual()
        self.media.write_bytes(b"corrupt--bytes")  # same length as original
        self.assertEqual(self.media.stat().st_size, len(b"original-bytes"))
        self.run_visual()
        self.assertEqual(self.calls, 2)
        self.assertEqual(self.media.read_bytes(), b"original-bytes")

    def test_missing_or_empty_output_forces_reacquisition(self):
        self.run_visual()
        self.media.unlink()
        self.run_visual()
        self.media.write_bytes(b"")
        self.run_visual()
        self.assertEqual(self.calls, 3)

    def test_old_size_only_checkpoint_is_not_promoted_as_verified(self):
        self.run_visual()
        data = json.loads(self.checkpoint.path.read_text())
        data["stages"]["visual"].pop("file_sha256")
        self.checkpoint.path.write_text(json.dumps(data))
        legacy = Checkpoint(42, self.root, mirror_to_db=False)
        self.assertFalse(legacy.is_done("visual", "same", [self.media]))
        self.run_visual(legacy)
        self.assertEqual(self.calls, 2)
        self.assertIn("file_sha256", legacy.get("visual"))

    def test_adding_removing_or_changing_provenance_sidecar_forces_reacquisition(self):
        sidecar = Path(str(self.media) + ".source.json")

        def acquire_with_sidecar():
            result = self.acquire()
            sidecar.write_text('{"provider":"verified"}')
            return result

        def run():
            return self.checkpoint.run(
                "visual", acquire_with_sidecar, input_hash="same",
                files_from_result=lambda result: _checkpoint_visual_files(result["path"]))

        run()
        sidecar.write_text('{"provider":"altered!"}')  # same length
        run()
        sidecar.unlink()
        run()
        self.assertEqual(self.calls, 3)
        self.assertIn(str(sidecar.resolve()), self.checkpoint.get("visual")["file_sha256"])

    def test_unexpected_new_sidecar_is_not_trusted(self):
        self.run_visual()
        Path(str(self.media) + ".source.json").write_text('{"provider":"unknown"}')
        self.run_visual()
        self.assertEqual(self.calls, 2)

    def test_missing_declared_output_marks_stage_failed_instead_of_done(self):
        with self.assertRaisesRegex(RuntimeError, "missing or empty"):
            self.checkpoint.run("voice", lambda: "result", files=["missing.wav"])
        self.assertEqual(self.checkpoint.get("voice")["status"], "failed")
        self.assertFalse(self.checkpoint.is_done("voice", files=["missing.wav"]))

    def test_incomplete_result_metadata_forces_a_new_attempt(self):
        self.run_visual()
        self.checkpoint.data["stages"]["visual"]["result"] = {"type": "image"}
        self.run_visual()
        self.assertEqual(self.calls, 2)

    def test_mutating_result_metadata_forces_a_new_attempt(self):
        self.run_visual()
        self.checkpoint.data["stages"]["visual"]["result"]["type"] = "video"
        self.run_visual()
        self.assertEqual(self.calls, 2)
        self.assertEqual(self.checkpoint.get("visual")["result"]["type"], "image")

    def test_partial_output_set_is_not_accepted_as_the_same_stage(self):
        self.run_visual()
        other = self.root / "other.jpg"
        other.write_bytes(b"other")
        self.checkpoint.mark("many", "done", input_hash="same", result={"ok": True},
                             files=[self.media, other])
        self.assertFalse(self.checkpoint.is_done("many", "same", [self.media]))
        self.assertTrue(self.checkpoint.is_done("many", "same", [self.media, other]))

    def test_input_change_and_resume_disable_still_force_reruns(self):
        self.run_visual()
        self.checkpoint.run("visual", self.acquire, input_hash="different",
                            files_from_result=lambda r: [r["path"]])
        with patch.dict(os.environ, {"AI_STUDIO_RESUME": "0"}):
            self.run_visual()
        self.assertEqual(self.calls, 3)


if __name__ == "__main__":
    unittest.main()
