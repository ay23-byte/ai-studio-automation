import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.narration_secondary_asr import corroborate, transcribe
from src.narration_phrase_qa import inspect_phrases, score


class SecondaryASRTests(unittest.TestCase):
    def test_strict_consensus(self):
        good=score("प्रकाश चलता है", "प्रकाश चलता है", language="hindi")
        bad=score("प्रकाश चलता है", "प्रकाश रुकता है", language="hindi")
        self.assertEqual(corroborate(good,good),("PASS","both_recognizers_match"))
        self.assertEqual(corroborate(good,bad),("REVIEW","recognizer_disagreement"))
        self.assertEqual(corroborate(bad,good),("REVIEW","recognizer_disagreement"))
        self.assertEqual(corroborate(bad,bad),("REVIEW","both_recognizers_require_review"))

    def test_secondary_cannot_certify_injected_primary(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio=Path(tmp)/"phrase.wav"
            audio.write_bytes(b"fixture")
            with patch.dict("os.environ",{"STUDIO_LOCAL_HINDI_CTC_MODEL":tmp}):
                with self.assertRaisesRegex(ValueError,"actual primary recognition"):
                    inspect_phrases([{"audio":str(audio),"expected":"प्रकाश"}],tmp,"hindi",
                        recognizer=lambda _: "प्रकाश",probe=lambda _: {"has_audio":True,"duration_seconds":1})

    def test_consensus_blocks_primary_only_pass(self):
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            audio=Path(tmp)/"phrase.wav"
            audio.write_bytes(b"fixture")
            model=SimpleNamespace(transcribe=lambda *a,**k: ([SimpleNamespace(text="प्रकाश चलता है")],None))
            fake_module=SimpleNamespace(WhisperModel=lambda *a,**k:model)
            with patch.dict(sys.modules,{"faster_whisper":fake_module}), patch.dict("os.environ",{"STUDIO_LOCAL_HINDI_CTC_MODEL":tmp}), patch("src.narration_secondary_asr.transcribe",return_value="प्रकाश रुकता है"):
                report=inspect_phrases([{"audio":str(audio),"expected":"प्रकाश चलता है"}],tmp,"hindi",probe=lambda _:{"has_audio":True,"duration_seconds":1})
            self.assertEqual(report["status"],"REVIEW")
            self.assertEqual(report["repair_candidates"],[0])
            self.assertEqual(report["phrases"][0]["primary_asr"]["status"],"PASS")
            self.assertEqual(report["phrases"][0]["secondary_asr"]["status"],"REVIEW")
            self.assertFalse(report["production_certified"])

    def test_homorganic_normalization_retains_meaning(self):
        self.assertEqual(score("ब्रह्मांड","ब्रह्माण्ड",language="hindi")["status"],"PASS")
        self.assertEqual(score("ब्रह्मांड","ब्रह्मान्ड",language="hindi")["status"],"REVIEW")
        self.assertEqual(score("बंद","बाद",language="hindi")["status"],"REVIEW")
