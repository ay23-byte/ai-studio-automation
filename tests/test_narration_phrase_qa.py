import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest
from pathlib import Path

from src.narration_phrase_qa import score, inspect_phrases, _load_local_whisper


class PhraseQATests(unittest.TestCase):
    def test_exact_mixed_script(self):
        result = score("Energy और ऊर्जा।", "energy और ऊर्जा")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["lexical_score"], 100)
        self.assertFalse(result["phonetic_accuracy_verified"])

    def test_missing_extra_and_incorrect(self):
        self.assertEqual(score("light moves fast", "light fast")["missing_words"], 1)
        self.assertEqual(score("light moves", "light moves fast")["extra_words"], 1)
        self.assertEqual(score("light moves", "light stops")["incorrect_words"], 1)
        self.assertEqual(score("light moves", "light stops")["lexical_score"], 50)

    def test_empty_recognition(self):
        result = score("प्रकाश चलता है", "")
        self.assertEqual(result["missing_words"], 3)
        self.assertEqual(result["status"], "REVIEW")

    def test_repeated_words_and_budget(self):
        self.assertEqual(score("one one two", "one two")["missing_words"], 1)
        for text in ("", "word "*401):
            with self.assertRaises(ValueError):
                score(text, "word")

    def test_inspection_identifies_phrase_and_never_certifies_mock(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp)/"phrase.wav"
            audio.write_bytes(b"fixture")
            phrases = [{"audio":str(audio),"expected":"light moves"},
                       {"audio":str(audio),"expected":"light stops"}]
            report = inspect_phrases(phrases, None, "english",
                recognizer=lambda _: "light moves",
                probe=lambda _: {"has_audio":True,"duration_seconds":2})
            self.assertEqual(report["repair_candidates"], [1])
            self.assertEqual(report["word_error_rate"], .25)
            self.assertEqual(report["status"], "REVIEW")
            self.assertEqual(len(report["phrases"][0]["audio_sha256"]),64)
            self.assertFalse(report["production_certified"])
            self.assertEqual(inspect_phrases(phrases[:1], None, "english",
                recognizer=lambda _: "light moves",
                probe=lambda _: {"has_audio":True,"duration_seconds":2})["status"], "REVIEW")

    def test_changed_audio_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp)/"phrase.wav"
            audio.write_bytes(b"original")
            def recognize(path):
                path.write_bytes(b"changed")
                return "light"
            with self.assertRaises(ValueError):
                inspect_phrases([{"audio":str(audio),"expected":"light"}],None,"english",
                    recognizer=recognize,probe=lambda _: {"has_audio":True,"duration_seconds":1})

    def test_reuse_local_model_but_recognize_every_phrase(self):
        _load_local_whisper.cache_clear()
        self.addCleanup(_load_local_whisper.cache_clear)
        model = Mock()
        model.transcribe.return_value = ([SimpleNamespace(text="light moves")], None)
        ctor = Mock(return_value=model)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                sys.modules, {"faster_whisper": SimpleNamespace(WhisperModel=ctor)}):
            source = Path(tmp)/"phrase.wav"
            source.write_bytes(b"fixture")
            phrase = [{"audio": str(source), "expected": "light moves"}]
            probe = lambda _: {"has_audio": True, "duration_seconds": 2}
            for _ in range(3):
                self.assertEqual(inspect_phrases(phrase, tmp, "english", probe=probe)["status"], "PASS")
            ctor.assert_called_once_with(str(Path(tmp).resolve()), device="cpu",
                                         compute_type="int8", local_files_only=True)
            self.assertEqual(model.transcribe.call_count, 3)
