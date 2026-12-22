"""Regression tests for fixed pre-production Hindi contrast qualification."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tools.narration_hindi_qualification import (CONTROLS, VOICES, qualify,
    diagnose_failed_contrasts, DIAGNOSTIC_CTC, DIAGNOSTIC_CTC_REVISION)
from src.narration_phrase_qa import score, inspect_phrases
from core.voice import synthesise, VoiceProviderUnavailable


class HindiQualificationTests(unittest.TestCase):
    def execute(self, *, passing=None, identical=False):
        calls = []
        decoded = []
        def synth(text, voice, path):
            calls.append((text, voice))
            path.write_text("same" if identical else voice+"\n"+text, encoding="utf-8")
        def inspect(phrases, model, language):
            beam = int(os.environ["STUDIO_HINDI_ASR_BEAM_SIZE"])
            rows = []
            for item in phrases:
                path = Path(item["audio"])
                voice, original = path.read_text(encoding="utf-8").split("\n", 1)
                observed = (original if (voice, beam) == passing else
                            CONTROLS[CONTROLS.index(original)//2*2+1])
                row = score(item["expected"], observed, language=language)
                row.update(audio_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           expected_sha256=hashlib.sha256(item["expected"].encode()).hexdigest())
                rows.append(row)
            decoded.append((voice, beam))
            return {"engine": "local_faster_whisper", "beam_size": beam, "phrases": rows,
                    "status": "PASS" if all(row["status"] == "PASS" for row in rows) else "REVIEW"}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,
                {"STUDIO_HINDI_ASR_BEAM_SIZE": "5"}):
            root = Path(temp)/"qualification"
            if passing:
                selected = qualify(Path(temp), root, synth=synth, inspect=inspect)
                self.assertEqual((selected["voice"], selected["beam_size"]), passing)
            else:
                with self.assertRaisesRegex(ValueError, "No Hindi voice/decoder passed"):
                    qualify(Path(temp), root, synth=synth, inspect=inspect,
                            diagnostic=lambda _: {"status": "PASS", "scope": "test cannot override"})
            self.assertEqual(os.environ["STUDIO_HINDI_ASR_BEAM_SIZE"], "5")
            result = json.loads((root/"qualification.json").read_text())
            self.assertEqual(result["status"], "PASS" if passing else "FAIL")
            if not passing:
                self.assertEqual(result["independent_ctc_diagnostic"]["status"], "PASS")
                self.assertIsNone(result["selection"])
            return calls, decoded, result

    def test_predeclared_calibration_can_select_other_voice_before_programme(self):
        calls, decoded, report = self.execute(passing=(VOICES[1], 1))
        self.assertEqual(len(calls), 8)
        self.assertEqual(decoded, [(voice, beam) for voice in VOICES[:2] for beam in (5, 1)])
        self.assertEqual([row["status"] for row in report["candidates"]], ["FAIL"]*3+["PASS"])
        self.assertTrue(all(row["status"] == "REVIEW" for row in report["candidates"][-1]["negative_controls"]))

    def test_default_voice_preferred_if_all_contrasts_pass(self):
        calls, decoded, _ = self.execute(passing=(VOICES[0], 5))
        self.assertEqual(len(calls), 4)
        self.assertEqual(decoded, [(VOICES[0], 5)])

    def test_systematic_wrong_inflection_cannot_qualify(self):
        _, decoded, result = self.execute()
        self.assertEqual(len(decoded), 2*len(VOICES))
        self.assertIsNone(result["selection"])

    def test_duplicate_audio_cannot_qualify(self):
        _, decoded, result = self.execute(identical=True)
        self.assertEqual(decoded, [])
        self.assertIsNone(result["selection"])

    def test_actual_regression_script_is_split_without_removing_words(self):
        script = ("गति का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें। "
                  "ऊष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।")
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
                "TTS_ENGINE": "edge", "TTS_REQUIRE_ENGINE": "edge", "TTS_PRONUNCIATION_MAP": "{}",
                "NVIDIA_TTS_ENABLED": "0"}), patch("core.voice._synth_all_edge",
                side_effect=RuntimeError("capture chunks")) as synth:
            with self.assertRaises(VoiceProviderUnavailable):
                synthesise(script, Path(temp), language="hindi", sentence_chunks=True)
            chunks = synth.call_args.args[0]
            self.assertEqual(len(chunks), 2)
            self.assertEqual(" ".join(chunks), script)
            self.assertTrue(chunks[-1].endswith("सके।"))

    def test_pinned_independent_ctc_keeps_raw_audio_and_both_scores(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root/VOICES[0]
            folder.mkdir()
            path = folder/"0.wav"
            path.write_bytes(b"original")
            download = Mock(return_value=str(root))
            recognize = Mock(return_value=CONTROLS[1])
            evidence = diagnose_failed_contrasts(root, download=download, recognize=recognize)
            self.assertEqual(evidence["scope"], "diagnostic_only_no_acceptance_override")
            download.assert_called_once_with(DIAGNOSTIC_CTC, revision=DIAGNOSTIC_CTC_REVISION,
                                             allow_patterns=["*.json", "pytorch_model.bin"])
            recognize.assert_called_once_with(path, str(root))
            self.assertEqual(evidence["rows"][0]["positive"]["status"], "REVIEW")
            self.assertEqual(evidence["rows"][0]["negative"]["status"], "PASS")

    def test_beam_is_fixed_and_recognizer_never_receives_expected_text(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
                "STUDIO_HINDI_ASR_BEAM_SIZE": "1", "STUDIO_LOCAL_HINDI_CTC_MODEL": ""}):
            path = Path(temp)/"phrase.wav"
            path.write_bytes(b"audio")
            model = Mock()
            model.transcribe.return_value = ([SimpleNamespace(text="वह काम कर सके")], None)
            with patch("src.narration_phrase_qa._load_local_whisper", return_value=model):
                report = inspect_phrases([{"audio": str(path), "expected": "वह काम कर सकें"}],
                    temp, "hindi", probe=lambda p: {"has_audio": True, "duration_seconds": 1})
            self.assertEqual(report["status"], "REVIEW")
            self.assertEqual(report["beam_size"], 1)
            model.transcribe.assert_called_once_with(str(path), language="hi",
                                                     condition_on_previous_text=False, beam_size=1)
