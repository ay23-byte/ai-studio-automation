"""Regression for malformed output before PN-016 independent phrase QA."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from core.voice import _synth_all_chatterbox, NarrationIncompleteError, VoiceProviderUnavailable


class ChatterboxInvalidAudioRecoveryTests(unittest.TestCase):
    def exercise(self, durations, *, expected_success, bad_screen=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            phrase = "Light moves through space."
            def synth(text, language, path):
                self.assertEqual((text, language), (phrase, "english"))
                self.assertFalse(path.exists())
                path.write_bytes(b"audio fixture"*230)
            with patch.dict(os.environ, {"CHATTERBOX_CACHE_DIR": ""}), patch(
                    "core.voice._chatterbox_phrase_signature", return_value="signature"), patch(
                    "core.voice._synth_chatterbox", side_effect=synth) as generate, patch(
                    "core.voice._dur", side_effect=durations), patch(
                    "core.voice._screen_narration_audio", side_effect=([NarrationIncompleteError("corrupt"), {"decoded_seconds": 2.0}] if bad_screen else None),
                    return_value={"decoded_seconds": 2.0}) as screen:
                if expected_success:
                    paths = _synth_all_chatterbox([phrase], "english", root)
                    self.assertEqual(paths, [root/"chatterbox_cache/signature.wav"])
                    metadata = json.loads(paths[0].with_suffix(".json").read_text())
                    self.assertEqual(metadata["duration_seconds"], 2.0)
                    self.assertEqual(metadata["size_bytes"], paths[0].stat().st_size)
                else:
                    with self.assertRaises(NarrationIncompleteError):
                        _synth_all_chatterbox([phrase], "english", root)
                    self.assertEqual(list((root/"chatterbox_cache").iterdir()), [])
                self.assertEqual(generate.call_count, len(durations))
                self.assertFalse(list((root/"chatterbox_cache").glob("*.partial.*")))
                return screen.call_count

    def test_real_reported_point_zero_six_second_failure_is_retried(self):
        self.assertEqual(self.exercise([.06, 2.0], expected_success=True), 1)

    def test_repeated_invalid_audio_never_publishes_cache(self):
        self.assertEqual(self.exercise([.06, .06, .06], expected_success=False), 0)

    def test_corrupt_probe_can_recover(self):
        bad = subprocess.CalledProcessError(1, "ffprobe")
        self.assertEqual(self.exercise([bad, 2.0], expected_success=True), 1)

    def test_screen_failure_retries_original(self):
        self.assertEqual(self.exercise([2.0, 2.0], expected_success=True, bad_screen=True), 2)

    def test_unavailable_provider_is_not_retried(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"CHATTERBOX_CACHE_DIR": ""}), patch(
                "core.voice._chatterbox_phrase_signature", return_value="signature"), patch(
                "core.voice._synth_chatterbox", side_effect=VoiceProviderUnavailable("no provider")) as gen:
            with self.assertRaises(VoiceProviderUnavailable):
                _synth_all_chatterbox(["Light moves."], "english", Path(tmp))
            gen.assert_called_once()

    def test_native_script_science_loanwords_preserve_lexical_plan(self):
        from core.voice import _chatterbox_spoken_text, _chatterbox_language_id
        source="light और air के पाठ में sound और heat समझें।"
        expected="लाइट और एयर के पाठ में साउंड और हीट समझें।"
        self.assertEqual(_chatterbox_language_id(source,"hinglish"),"hi")
        self.assertEqual(_chatterbox_spoken_text(source,"hi"),expected)
        self.assertEqual(_chatterbox_spoken_text("Light and air.","en"),"Light and air.")
        self.assertEqual(_chatterbox_spoken_text("https://air.example/ light_sensor air2", "hi"),
                         "https://air.example/ light_sensor air2")
