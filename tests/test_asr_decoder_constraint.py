"""Keep the CI decoder on the version that passed English inspection."""
from pathlib import Path
import unittest


class DecoderConstraint(unittest.TestCase):
    def test_ci_constrains_existing_transitive_av(self) -> None:
        root = Path(__file__).resolve().parents[1]
        ci = (root / "requirements-ci.txt").read_text().splitlines()
        self.assertIn("-c constraints-asr.txt", ci)
        pins = (root / "constraints-asr.txt").read_text().splitlines()
        self.assertIn("av==18.1.1", pins)
