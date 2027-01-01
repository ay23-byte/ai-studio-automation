"""Operational failures must stay distinguishable from heard word edits."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from src.narration_phrase_repair import repair


class InspectionErrors(TestCase):
    def test_decoder_exception_is_actionable_but_private(self) -> None:
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "phrase.wav"
            source.write_bytes(b"fixture")
            out = Path(tmp) / "qa"
            synth = Mock()

            def inspect(*args, **kwargs):
                raise TypeError("private diagnostic " + str(source))

            report = repair([{"audio": str(source), "expected": "light"}], None, "english", out,
                            synth=synth, signature=lambda *_: "voice", inspector=inspect)
            self.assertEqual(report["status"], "REVIEW")
            self.assertEqual(report["unresolved"], [0])
            self.assertFalse((out / "accepted").exists())
            synth.assert_not_called()
            evidence = (out / "repair_report.json").read_text()
            self.assertNotIn(str(source), evidence)
            self.assertNotIn("private diagnostic", evidence)
            row = json.loads(evidence)["history"][0]["attempts"][0]
            self.assertEqual(row["error"], "TypeError")
            self.assertEqual(row["stage"], "inspection")
            self.assertEqual(row["attempt"], 0)
            self.assertIn("faster-whisper", row["versions"])
            self.assertIn("av", row["versions"])
            self.assertIn("narration_phrase_repair", row["frames"][-1])
