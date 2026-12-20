"""PN-016 offline verification tests; not a substitute for the real matrix."""
import hashlib
import json
import os
import re
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
import tempfile
import unittest
from pathlib import Path

from tools.narration_duration_acceptance import (LANGUAGES, MINUTES, ENGINES,
    aggregate, corpus, execute_case, verify_case, write)


class DurationAcceptanceTests(unittest.TestCase):
    def test_all_cases_have_sized_nonempty_distinct_sentences(self):
        # Include the actual faster English calibration and both supported
        # rate boundaries; the original 150 WPM test missed the live failure.
        for language in LANGUAGES:
            for minutes in MINUTES:
                for rate in (65, 150, 208.08419038507535, 230, 260):
                    with self.subTest(language=language, minutes=minutes, rate=rate):
                        text = corpus(language, minutes, rate)
                        target = int(minutes*rate*.95)
                        self.assertGreaterEqual(len(text.split()), target)
                        self.assertLess(len(text.split()), target+40)
                        sentences = re.split(r"(?<=[।!?])\s+|(?<=[.!?])\s+", text)
                        self.assertEqual(len(sentences), len(set(sentences)))
                        # Production _speech_chunks groups complete sentences.
                        # Keep the conservative upper bound within the actual
                        # phrase-repair acceptance budget of 500 phrases.
                        self.assertLessEqual(len(sentences), 500)
        mixed = corpus("hinglish", 1, 150)
        self.assertRegex(mixed, r"[अ-ह]")
        self.assertRegex(mixed, r"[A-Za-z]")

    def test_early_corpus_failure_retains_calibration_and_diagnostics(self):
        def fake_synthesis(script, folder, *, language):
            folder.mkdir()
            ref = folder/"voice.wav"
            ref.write_bytes(b"fixture reference")
            write(folder/"narration_synthesis_report.json",
                  {"actual_engine": "chatterbox", "fallback_reason": None})
            return ref, []

        downloader = Mock()
        modules = {
            "huggingface_hub": SimpleNamespace(snapshot_download=downloader),
            "core.voice": SimpleNamespace(synthesise=fake_synthesis),
            "core.ffmpeg_utils": SimpleNamespace(probe_streams=lambda _: {"duration_seconds": 8.4}),
        }
        with tempfile.TemporaryDirectory() as temp, patch.dict(sys.modules, modules), patch.dict(os.environ), patch(
                "tools.narration_duration_acceptance.corpus", side_effect=ValueError("fixture corpus failure")):
            root = Path(temp)/"case"
            result = execute_case("english", 30, root)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("fixture corpus failure", result["error"])
            self.assertGreater(result["calibration_words_per_minute"], 200)
            self.assertEqual(result["calibration_duration_seconds"], 8.4)
            self.assertTrue((root/"evidence/reference.wav").is_file())
            self.assertTrue((root/"evidence/reference_synthesis_report.json").is_file())
            self.assertEqual(json.loads((root/"evidence/case_diagnostic.json").read_text()), result)
            self.assertEqual(json.loads((root/"case.json").read_text()), result)
            downloader.assert_not_called()

    def test_invalid_calibration_or_duration_refused(self):
        for language, minutes, rate in (("english", 2, 150), ("hindi", 1, 0), ("invalid", 1, 150)):
            with self.assertRaises(ValueError):
                corpus(language, minutes, rate)

    def fixture_row(self, language, minutes):
        return {"language": language, "minutes": minutes, "status": "PASS",
                "provider": ENGINES[language], "duration_seconds": minutes*60,
                "production_certified": False, "video_sync_verified": False,
                "lexical": "PASS", "speaker": "MATCH", "mastering": "TECHNICAL_PASS",
                "audio_sha256": hashlib.sha256(f"{language}-{minutes}".encode()).hexdigest()}

    def test_aggregate_does_not_accept_missing_or_failed_cases(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(aggregate(root)["passed"], 0)
            for lang in LANGUAGES:
                for mins in MINUTES:
                    folder = root/f"pn016-summary-{lang}-{mins}"
                    folder.mkdir()
                    write(folder/"case.json", self.fixture_row(lang, mins))
            self.assertEqual(aggregate(root)["passed"], 18)
            path = root/"pn016-summary-hindi-30"/"case.json"
            bad = self.fixture_row("hindi", 30)
            bad["duration_seconds"] = 300
            write(path, bad)
            self.assertEqual(aggregate(root)["passed"], 17)
            self.assertEqual(aggregate(root)["status"], "FAIL")

    def test_gate_requires_real_provider_hash_and_duration(self):
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp)/"voice.wav"
            audio.write_bytes(b"dummy evidence")
            script = "Light travels through space."
            digest = hashlib.sha256(audio.read_bytes()).hexdigest()
            report = {"actual_engine": "chatterbox", "requested_engine": "chatterbox",
                      "language": "english", "fallback_reason": None, "audio_sha256": digest,
                      "text_sha256": hashlib.sha256(script.encode()).hexdigest(), "chunk_count": 1,
                      "strict_narration_qa": {"status": "TECHNICAL_PASS", "repair_status": "PASS",
                        "speaker_status": "MATCH", "mastering_status": "TECHNICAL_PASS", "audio_sha256": digest}}
            self.assertEqual(verify_case(report, "english", 1, script, audio, 60, [(0,60,script)])["lexical"], "PASS")
            for duration in (5, 80, float("nan")):
                with self.assertRaises(ValueError):
                    verify_case(report, "english", 1, script, audio, duration, [(0,60,script)])
            report["strict_narration_qa"]["speaker_status"] = "REVIEW"
            with self.assertRaises(ValueError):
                verify_case(report, "english", 1, script, audio, 60, [(0,60,script)])

    def test_exact_audio_hash_is_required(self):
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp)/"voice.wav"
            audio.write_bytes(b"new")
            report = {"actual_engine": "edge", "requested_engine": "edge",
                      "language": "hindi", "fallback_reason": None, "audio_sha256": "0"*64,
                      "text_sha256": hashlib.sha256("प्रकाश".encode()).hexdigest()}
            with self.assertRaises(ValueError):
                verify_case(report, "hindi", 1, "प्रकाश", audio, 60, [(0,60,"प्रकाश")])


if __name__ == "__main__":
    unittest.main()
