"""Repair evidence must survive competing writers and interrupted commits."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from core.repair_history import HISTORY_FILE, record_repair


class RepairJournalTests(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / HISTORY_FILE

    def append(self, index: int) -> None:
        record_repair(self.root, stage="pictures", defect="frame", root_cause="dark",
                      strategy="replace", outcome="repaired", shot=index)

    def test_concurrent_entries_survive(self) -> None:
        with ThreadPoolExecutor(max_workers=8) as writers:
            list(writers.map(self.append, range(24)))
        self.assertCountEqual([e["shot"] for e in json.loads(self.path.read_bytes())], range(24))

    def test_failed_replace_preserves_previous_history(self) -> None:
        self.append(1)
        before = self.path.read_bytes()
        with patch("os.replace", side_effect=OSError("disk full")):
            self.append(2)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_corrupt_evidence_is_preserved_before_reset(self) -> None:
        for index, damaged in enumerate((b"{", b"{}", b"\xff")):
            self.path.write_bytes(damaged)
            self.append(index)
            self.assertIn(damaged, [p.read_bytes() for p in self.root.glob("repair_history.json.*.corrupt")])
            self.assertEqual(json.loads(self.path.read_bytes())[0]["shot"], index)

    def test_read_failure_does_not_erase_existing_history(self) -> None:
        self.append(1)
        before = self.path.read_bytes()
        with patch.object(Path, "read_bytes", side_effect=PermissionError), \
             patch.object(Path, "read_text", side_effect=PermissionError):
            self.append(2)
        self.assertEqual(self.path.read_bytes(), before)
