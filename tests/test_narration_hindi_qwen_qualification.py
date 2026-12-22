import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from src.narration_hindi_pronunciation import provider_text
from src.narration_phrase_qa import score
from src.narration_qwen_asr import QWEN_ID
from tools.narration_hindi_qualification import QWEN_CONTROLS, qualify_qwen, valid_qwen_selection


class FixedHindiQualificationTests(unittest.TestCase):
    def test_pronunciation_keeps_oral_ending_and_exact_word_boundaries(self):
        self.assertEqual(provider_text("जाए, जाएँ और आए, आएँ।", "glide-nasal"),
                         "जाए, जायें और आए, आयें।")
        self.assertEqual(provider_text("जाए, जाएँ और आए, आएँ।", "nasal-mark"),
                         "जाए, जाएं और आए, आएं।")
        self.assertEqual(provider_text("समझाएँ जाएँगी आ जाएँ।","glide-nasal"),
                         "समझायें जाएँगी आ जायें।")
        self.assertEqual(provider_text("समझाए समझाएँ सीमाएँ","nasal-mark"),"समझाए समझायें सीमाएं")
        with self.assertRaises(ValueError):
            provider_text("जाएँ","wrong")

    def test_all_eight_positive_and_negative_controls_required(self):
        def synth(text,voice,path):
            path.write_bytes((voice+provider_text(text,os.environ["STUDIO_HINDI_TTS_PRONUNCIATION_POLICY"])).encode())
        def inspect(phrases, model, language):
            rows=[]
            for phrase in phrases:
                i=QWEN_CONTROLS.index(phrase["expected"])
                observed=phrase["expected"]
                if bad and i==len(QWEN_CONTROLS)-1:
                    observed=QWEN_CONTROLS[i ^ 1]
                row=score(phrase["expected"],observed,language="hindi")
                row.update(audio_sha256=hashlib.sha256(Path(phrase["audio"]).read_bytes()).hexdigest(),
                           expected_sha256=hashlib.sha256(phrase["expected"].encode()).hexdigest())
                rows.append(row)
            return {"engine":"local_qwen3_asr","asr_model":QWEN_ID,"recognition_language_policy":"unprompted_declared_hindi_v1",
                    "status":"PASS" if all(r["status"]=="PASS" for r in rows) else "REVIEW","phrases":rows}
        for bad in (True,False):
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{"STUDIO_HINDI_ASR_ENGINE":"","STUDIO_HINDI_TTS_PRONUNCIATION_POLICY":""}):
                path=Path(tmp)/"qualification"
                if bad:
                    with self.assertRaisesRegex(ValueError,"eight real contrasts"):
                        qualify_qwen("model",path,synth=synth,inspect=inspect)
                else:
                    self.assertTrue(valid_qwen_selection(qualify_qwen("model",path,synth=synth,inspect=inspect)))
                self.assertEqual(json.loads((path/"qualification.json").read_text())["status"],"FAIL" if bad else "PASS")
                self.assertEqual(os.environ["STUDIO_HINDI_ASR_ENGINE"],"")
                self.assertEqual(os.environ["STUDIO_HINDI_TTS_PRONUNCIATION_POLICY"],"")

    def test_real_historical_screen_blocks_bad_first_narrator_and_keeps_fixed_alternate(self):
        class Screen:
            calls=[]
            def identity(self,voice,policy):
                # Both policies yield identical script in the failed stress corpus.
                return (voice,"exact same spoken stress text")
            def __call__(self,model,voice,policy,folder):
                self.calls.append((voice,policy))
                return {"status":"REVIEW" if voice=="hi-IN-MadhurNeural" else "PASS",
                        "report_sha256":"a"*64}
        def synth(text,voice,path):
            path.write_bytes((voice+text).encode())
        def inspect(phrases,model,language):
            rows=[]
            for phrase in phrases:
                text=phrase["expected"]
                row=score(text,text,language="hindi")
                row.update(audio_sha256=hashlib.sha256(Path(phrase["audio"]).read_bytes()).hexdigest(),
                           expected_sha256=hashlib.sha256(text.encode()).hexdigest())
                rows.append(row)
            return {"engine":"local_qwen3_asr","asr_model":QWEN_ID,
                    "recognition_language_policy":"unprompted_declared_hindi_v1",
                    "status":"PASS","phrases":rows}
        with tempfile.TemporaryDirectory() as tmp:
            evidence=Path(tmp)/"qualification"
            screen=Screen()
            selection=qualify_qwen("model",evidence,synth=synth,inspect=inspect,stress_probe=screen)
            self.assertEqual(selection["voice"],"hi-IN-SwaraNeural")
            self.assertEqual(selection["historical_stress_sha256"],"a"*64)
            self.assertEqual(screen.calls,[("hi-IN-MadhurNeural","nasal-mark"),("hi-IN-SwaraNeural","nasal-mark")])
            report=json.loads((evidence/"qualification.json").read_text())
            self.assertEqual(report["candidates"][0]["historical_stress"]["status"],"REVIEW")
            self.assertTrue(report["candidates"][1]["historical_stress_reused"])
            self.assertEqual(report["candidates"][2]["status"],"PASS")
 
if __name__=="__main__":
    unittest.main()
