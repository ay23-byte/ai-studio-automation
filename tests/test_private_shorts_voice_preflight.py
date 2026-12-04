import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


class PrivateShortsVoicePreflightTests(unittest.TestCase):
    def test_requested_reference_fails_closed_without_leaking_the_token(self):
        workflow = yaml.safe_load(Path(".github/workflows/make_shorts.yml").read_text(encoding="utf-8"))
        build = workflow["jobs"]["build"]
        policy = build["env"]["USE_PRIVATE_VOICE"]
        self.assertIn("inputs.narration_voice == 'private_reference'", policy)
        self.assertIn("vars.GENERAL_SHORTS_VOICE == 'private_reference'", policy)
        self.assertNotIn("vars.GENERAL_SHORTS_VOICE !=", policy)
        steps = build["steps"]
        first = next(i for i, step in enumerate(steps) if step.get("id") == "voice_checkout") - 1
        preflight, checkout, require = steps[first:first + 3]
        for step in (preflight, checkout, require):
            self.assertEqual(step["if"], "env.USE_PRIVATE_VOICE == 'true'")
        self.assertTrue(checkout["continue-on-error"])
        self.assertFalse(checkout["with"]["persist-credentials"])

        with tempfile.TemporaryDirectory() as work:
            summary = Path(work) / "summary.md"
            voice = Path(work) / "private-voice-reference" / "reference.wav"

            def run_gate(step, token, outcome="success"):
                return subprocess.run(
                    ["bash", "-c", step["run"]], cwd=work, capture_output=True, text=True,
                    env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary),
                         "VOICE_REFERENCE_TOKEN": token, "VOICE_CHECKOUT_OUTCOME": outcome},
                )

            self.assertEqual(run_gate(preflight, " \t").returncode, 1)
            self.assertEqual(run_gate(preflight, "fixture-token").returncode, 0)
            self.assertEqual(run_gate(require, "fixture-token", "failure").returncode, 1)
            voice.parent.mkdir()
            voice.touch()
            self.assertEqual(run_gate(require, "fixture-token").returncode, 1)
            voice.write_bytes(b"fixture")
            self.assertEqual(run_gate(require, "fixture-token").returncode, 0)
            report = summary.read_text(encoding="utf-8")
            self.assertIn("Set the CHATTERBOX_REFERENCE_TOKEN", report)
            self.assertIn("CHATTERBOX_REFERENCE_REPO", report)
            self.assertIn("nonempty reference.wav", report)
            self.assertNotIn("fixture-token", report)
