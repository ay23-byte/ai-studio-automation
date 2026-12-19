import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.narration_production_gate import NarrationGate


class ProductionGateTests(unittest.TestCase):
    def gate(self, root):
        gate=NarrationGate.__new__(NarrationGate)
        gate.root=root
        gate.language="english"
        gate.whisper=root
        gate.speaker=root
        gate.reference=root/"reference.wav"
        gate.reference_hash="reference"
        gate.report={"status":"REVIEW","production_certified":False}
        return gate

    def test_repair_failure_blocks_assembly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            with patch("src.narration_production_gate.repair",return_value={"status":"REVIEW"}):
                with self.assertRaises(ValueError):
                    gate.repair_phrases([root/"bad.wav"],["Light moves."])
            self.assertEqual(gate.report["repair_status"],"REVIEW")

    def test_verified_repaired_audio_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            def fake_repair(*args,**kwargs):
                ready=root/"repair"/"accepted"
                ready.mkdir(parents=True)
                path=ready/"0000.wav"
                path.write_bytes(b"repaired")
                (ready/"manifest.json").write_text(json.dumps([dict(phrase_index=0,expected="Light moves.",
                    audio=path.name,audio_sha256=hashlib.sha256(b"repaired").hexdigest())]))
                return {"status":"PASS"}
            with patch("src.narration_production_gate.repair",side_effect=fake_repair):
                paths=gate.repair_phrases([root/"bad.wav"],["Light moves."])
            self.assertEqual(paths[0].read_bytes(),b"repaired")

    def test_speaker_failure_blocks_mastering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            with patch("src.narration_production_gate.probe_streams",return_value={"duration_seconds":12}), patch("src.narration_production_gate.inspect_audio",return_value={"status":"REVIEW"}), patch("src.narration_production_gate.master") as mastering:
                with self.assertRaises(ValueError):
                    gate.finalize(root/"voice.wav")
                mastering.assert_not_called()

    def test_master_duration_and_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            audio=root/"voice.wav"
            audio.write_bytes(b"voice")
            (root/"master").mkdir()
            out=root/"master"/"master.wav"
            out.write_bytes(b"master")
            speaker={"status":"MATCH","audio_sha256":hashlib.sha256(b"voice").hexdigest()}
            report={"status":"TECHNICAL_PASS","output_sha256":hashlib.sha256(b"master").hexdigest()}
            with patch("src.narration_production_gate.probe_streams",return_value={"duration_seconds":12}), patch("src.narration_production_gate.inspect_audio",return_value=speaker), patch("src.narration_production_gate.master",return_value=report):
                self.assertEqual(gate.finalize(audio),out)
            self.assertEqual(gate.report["status"],"TECHNICAL_PASS")
            self.assertFalse(gate.report["production_certified"])

    def test_edge_repair_uses_fixed_voice_and_original_words(self):
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            gate.engine="edge"
            gate.language="hindi"
            gate.edge_voice="hi-IN-MadhurNeural"
            sentence="प्रकाश चलता है।"
            def fake_repair(phrases, model, language, destination, **kwargs):
                self.assertEqual(phrases[0]["expected"],sentence)
                self.assertEqual(kwargs["max_attempts"],3)
                signature=kwargs["signature"](sentence,language)
                kwargs["synth"](sentence,language,root/"first.wav")
                kwargs["synth"](sentence,language,root/"second.wav")
                self.assertEqual(signature,kwargs["signature"](sentence,language))
                return {"status":"REVIEW"}
            with patch("src.narration_production_gate.repair",side_effect=fake_repair), patch("core.voice._synth_edge",new_callable=AsyncMock) as synth, patch("core.voice._to_wav"):
                with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                    gate.repair_phrases([root/"original.wav"],[sentence])
                self.assertEqual([call.args[:4] for call in synth.await_args_list],[
                    (sentence,"hi-IN-MadhurNeural","-12%","+0Hz"),
                    (sentence,"hi-IN-MadhurNeural","0%","+0Hz")])

    def test_edge_reference_voice_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("core.voice._LAST_EDGE_VOICE","hi-IN-MadhurNeural"), patch.dict("os.environ",{"STUDIO_SPEAKER_REFERENCE_VOICE":"hi-IN-SwaraNeural"}):
                with self.assertRaisesRegex(ValueError,"Reference voice must match"):
                    NarrationGate(tmp,"hindi","edge")

    def test_other_edge_languages_and_robotic_provider_rejected(self):
        for language,engine in (("english","edge"),("hinglish","edge"),("hindi","espeak-ng")):
            with self.assertRaises(ValueError):
                NarrationGate(".",language,engine)
