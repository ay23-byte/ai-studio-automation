"""Cross-stage repair history for core runs (§9.7 — record every repair)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.repair_history import HISTORY_FILE, record_repair


class RepairHistoryTests(unittest.TestCase):
    def test_record_creates_history_with_the_full_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            entry = record_repair(
                tmp, stage="pictures", defect="black frame",
                root_cause="unusable stock photo", strategy="replace_broll_picture",
                outcome="repaired", shot=3, attempts=1)
            history = json.loads((Path(tmp) / HISTORY_FILE).read_text())
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["stage"], "pictures")
            self.assertEqual(history[0]["defect"], "black frame")
            self.assertEqual(history[0]["root_cause"], "unusable stock photo")
            self.assertEqual(history[0]["strategy"], "replace_broll_picture")
            self.assertEqual(history[0]["outcome"], "repaired")
            self.assertEqual(history[0]["shot"], 3)
            self.assertIn("ts", history[0])
            self.assertEqual(entry["outcome"], "repaired")

    def test_entries_append_across_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            record_repair(tmp, stage="pictures", defect="a", root_cause="a",
                          strategy="replace", outcome="repaired")
            record_repair(tmp, stage="shorts_media", defect="b", root_cause="b",
                          strategy="same_scene_retry", outcome="repaired")
            history = json.loads((Path(tmp) / HISTORY_FILE).read_text())
            self.assertEqual([item["stage"] for item in history],
                             ["pictures", "shorts_media"])

    def test_escalated_outcome_is_recorded_not_hidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            record_repair(tmp, stage="shorts_media", defect="no visual",
                          root_cause="providers exhausted",
                          strategy="disclosed_explainer_card",
                          outcome="escalated")
            history = json.loads((Path(tmp) / HISTORY_FILE).read_text())
            self.assertEqual(history[0]["outcome"], "escalated")

    def test_recording_never_raises_even_for_a_bad_path(self):
        # Best-effort evidence: an unwritable location must not break the build.
        entry = record_repair(
            "\x00/not/a/real/path", stage="pictures", defect="x",
            root_cause="x", strategy="x", outcome="failed")
        self.assertEqual(entry["outcome"], "failed")

    def test_corrupt_history_file_starts_a_fresh_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / HISTORY_FILE).write_text("{not json")
            record_repair(tmp, stage="pictures", defect="a", root_cause="a",
                          strategy="replace", outcome="repaired")
            history = json.loads((Path(tmp) / HISTORY_FILE).read_text())
            self.assertEqual(len(history), 1)

    def test_pipeline_wiring_writes_picture_repairs_into_history(self):
        """The pipeline's picture-repair loop must feed the unified file."""
        import inspect
        from core import pipeline
        source = inspect.getsource(pipeline)
        self.assertIn("record_repair(bd, stage=\"pictures\"", source)
        self.assertIn("record_repair(bd, stage=\"shorts_media\"", source)
        self.assertIn("strategy=\"same_scene_retry\"", source)
        self.assertIn("strategy=\"disclosed_explainer_card\"", source)


if __name__ == "__main__":
    unittest.main()
