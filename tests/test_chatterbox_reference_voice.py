import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from core import voice


class ChatterboxReferenceVoiceTests(unittest.TestCase):
    def tearDown(self):
        voice._CHATTERBOX_MODEL = None

    def test_reference_audio_is_passed_to_chatterbox(self):
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "reference.wav"
            reference.write_bytes(b"R" * 2048)
            generated = {}

            class Audio:
                def detach(self):
                    return self

                def cpu(self):
                    return self

            class Model:
                sr = 24000

                def generate(self, text, **kwargs):
                    generated.update(kwargs)
                    return Audio()

            fake_torchaudio = types.SimpleNamespace(
                save=lambda path, audio, sample_rate: Path(path).write_bytes(b"W" * 2048)
            )
            env = {
                "CHATTERBOX_REFERENCE_AUDIO_PATH": str(reference),
                "CHATTERBOX_REFERENCE_REQUIRED": "true",
                "CHATTERBOX_CFG_WEIGHT": "0.3",
            }
            with patch.dict(os.environ, env, clear=False), patch.dict(
                sys.modules, {"torchaudio": fake_torchaudio}
            ), patch.object(voice, "_get_chatterbox", return_value=Model()):
                language = voice._synth_chatterbox("Hello duniya", "hinglish", Path(directory) / "out.wav")

            self.assertEqual(language, "en")
            self.assertEqual(generated["audio_prompt_path"], str(reference))
            self.assertEqual(generated["cfg_weight"], 0.3)
            self.assertEqual(generated["language_id"], "en")

    def test_completed_narration_is_rebuilt_when_the_reference_changes(self):
        from core import pipeline
        from core.jobs import Checkpoint

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference.wav"
            audio = root / "voice.wav"
            audio.write_bytes(b"audio")
            checkpoint = Checkpoint(1, root, mirror_to_db=False)
            def fake_synthesise(text, build_dir, language, gender):
                import hashlib
                import json
                report = {"audio_sha256": voice._file_sha256(audio), "language": language,
                          "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                          "signal_screen": {"version": 1, "phrase_count": 1,
                                            "minimum_phrase_non_silent_seconds": 0.5,
                                            "assembled_non_silent_seconds": 0.9},
                          "assembled_duration_seconds": 1.0}
                (root / "narration_synthesis_report.json").write_text(json.dumps(report))
                return audio, [(0, 1, text)]  # isolated cache-identity fixture, not speech
            with patch.dict(os.environ, {"CHATTERBOX_REFERENCE_AUDIO_PATH": str(reference),
                                         "TTS_ENGINE": "chatterbox"}), patch.object(
                    pipeline, "synthesise", side_effect=fake_synthesise) as synthesise:
                for data in (b"A" * 2048, None, b"B" * 4096):
                    if data:
                        reference.write_bytes(data)
                    pipeline._voice_stage(checkpoint, "Hello", root, "english", "male")
            self.assertEqual(synthesise.call_count, 2)

    def test_required_missing_reference_fails_closed(self):
        with patch.dict(os.environ, {
            "CHATTERBOX_REFERENCE_AUDIO_PATH": "",
            "CHATTERBOX_REFERENCE_REQUIRED": "true",
        }, clear=False):
            with self.assertRaisesRegex(RuntimeError, "PATH is empty"):
                voice._chatterbox_reference_audio()

    def test_reference_identity_is_part_of_phrase_cache_signature(self):
        with tempfile.TemporaryDirectory() as directory:
            reference = Path(directory) / "reference.wav"
            reference.write_bytes(b"A" * 2048)
            with patch.dict(os.environ, {
                "CHATTERBOX_REFERENCE_AUDIO_PATH": str(reference),
                "CHATTERBOX_REFERENCE_REQUIRED": "true",
            }, clear=False):
                first = voice._chatterbox_phrase_signature("Hello duniya", "hinglish")
                reference.write_bytes(b"B" * 2048)
                second = voice._chatterbox_phrase_signature("Hello duniya", "hinglish")
            self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
