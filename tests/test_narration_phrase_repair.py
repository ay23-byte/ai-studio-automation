import hashlib
import tempfile
import unittest
from pathlib import Path

from src.narration_phrase_repair import repair


class RepairTests(unittest.TestCase):
    def exercise(self, fail=False, bad_identity=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a,b=root/"a.wav",root/"b.wav"
            a.write_bytes(b"good")
            b.write_bytes(b"bad")
            calls=[]
            def synth(text, language, path):
                calls.append((text,language))
                path.write_bytes(b"bad" if fail else b"fixed")
            def signature(text,language):
                return "changed" if bad_identity and calls else "fixed-voice:"+text
            def inspector(phrases,model,language):
                path=Path(phrases[0]["audio"])
                expected=phrases[0]["expected"]
                ok=path.read_bytes() in (b"good",b"fixed")
                status="PASS" if ok else "REVIEW"
                return {"status":status,"engine":"local_faster_whisper","phrases":[{
                    "status":status,"word_error_rate":0 if ok else 1,
                    "edits":[] if ok else [{"kind":"missing"}],
                    "audio_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
                    "expected_sha256":hashlib.sha256(expected.encode()).hexdigest()}]}
            out=root/"out"
            result=repair([{"audio":str(a),"expected":"light"},{"audio":str(b),"expected":"ऊर्जा"}],
                          None,"hinglish",out,synth=synth,signature=signature,inspector=inspector)
            self.assertEqual(a.read_bytes(),b"good")
            self.assertEqual(b.read_bytes(),b"bad")
            self.assertTrue((out/"repair_report.json").is_file())
            if result["status"]=="PASS":
                self.assertEqual((out/"accepted/0000.wav").read_bytes(),b"good")
                self.assertEqual((out/"accepted/0001.wav").read_bytes(),b"fixed")
                self.assertTrue((out/"accepted/manifest.json").is_file())
            else:
                self.assertFalse((out/"accepted").exists())
            return result,calls

    def test_only_defective_phrase_regenerated(self):
        result,calls=self.exercise()
        self.assertEqual(result["status"],"PASS")
        self.assertEqual(calls,[("ऊर्जा","hinglish")])
        self.assertFalse(result["speaker_identity_verified"])

    def test_unresolved_batch_rejected(self):
        result,calls=self.exercise(fail=True)
        self.assertEqual(result["status"],"REVIEW")
        self.assertEqual(result["unresolved"],[1])
        self.assertEqual(len(calls),2)

    def test_changed_speaker_configuration_rejected(self):
        result,calls=self.exercise(bad_identity=True)
        self.assertEqual(result["status"],"REVIEW")
        self.assertEqual(len(calls),1)

    def test_invalid_retry_budget(self):
        with self.assertRaises(ValueError):
            repair([],None,"english","unused",max_attempts=4)
