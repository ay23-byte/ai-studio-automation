import hashlib
import tempfile
import unittest
from pathlib import Path

from src.narration_phrase_repair import repair


class RepairTests(unittest.TestCase):
    def exercise(self, fail=False, bad_identity=False, transient_error=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a,b=root/"a.wav",root/"b.wav"
            a.write_bytes(b"good")
            b.write_bytes(b"bad")
            calls=[]
            def synth(text, language, path):
                calls.append((text,language))
                if transient_error and len(calls)==1:
                    raise RuntimeError("temporary synthesis outage")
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
            saved = []
            result=repair([{"audio":str(a),"expected":"light"},{"audio":str(b),"expected":"ऊर्जा"}],
                          None,"hinglish",out,synth=synth,signature=signature,inspector=inspector,
                          checkpoint=lambda i, path, digest: saved.append((i, path.read_bytes(), digest)))
            self.assertEqual(saved, [(0, b"good", hashlib.sha256(b"good").hexdigest())])
            self.assertEqual(a.read_bytes(),b"good")
            self.assertEqual(b.read_bytes(),b"bad")
            self.assertTrue((out/"repair_report.json").is_file())
            if result["status"]=="PASS":
                self.assertEqual((out/"accepted/0000.wav").read_bytes(),b"good")
                self.assertEqual((out/"accepted/0001.wav").read_bytes(),b"fixed")
                self.assertTrue((out/"accepted/manifest.json").is_file())
            else:
                self.assertFalse((out/"accepted").exists())
                for row in result["rejected_audio"]:
                    rejected=out/row["audio"]
                    self.assertTrue(rejected.is_file())
                    self.assertEqual(hashlib.sha256(rejected.read_bytes()).hexdigest(),row["audio_sha256"])
            return result,calls

    def test_english_overlap_requires_independent_english_and_exact_hindi(self):
        import os
        import wave
        from unittest.mock import patch
        from tools.narration_duration_acceptance import corpus_sentences
        from src.narration_hindi_pronunciation import hinglish_phrases

        # Raw readings from 50854649612. The English span has its own
        # exact ASR check. Its mixed-window transliteration cannot pass it.
        sentences = list(corpus_sentences("hinglish"))
        for i, prefix in ((108, "दी अर्थ"), (181, "दस काय")):
            head, clause = hinglish_phrases([sentences[i]])
            target = clause.replace("जाँचना", "जांचना")
            short = target.replace("की ", "कि ", 1)
            for english, mixed, isolated, status in (
                    (head, prefix+" "+target, short, "PASS"),
                    (prefix, prefix+" "+target, short, "REVIEW"),
                    (head, prefix+" "+short, short, "REVIEW"),
                    (head, prefix+" "+target[3:], short, "REVIEW"),
                    (head, prefix+" एक "+target, short, "REVIEW"),
                    (head, prefix+" "+target, "एक "+short, "REVIEW")):
                with self.subTest(i=i, english=english, mixed=mixed, isolated=isolated), \
                        tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    inputs = []
                    for n, text in enumerate((head, clause)):
                        path = root/f"{n}.wav"
                        with wave.open(str(path), "wb") as wav:
                            wav.setparams((1, 2, 16000, 0, "NONE", ""))
                            wav.writeframes(bytes(16000))
                        inputs.append({"audio": str(path), "expected": text})
                    with patch.dict(os.environ, STUDIO_HINGLISH_ASR_ENGINE="qwen3"), patch(
                            "src.narration_qwen_asr.transcribe",
                            side_effect=[(english, "English"), (mixed, "Hindi"), (isolated, "Hindi")]) as decode:
                        result = repair(inputs, root, "hinglish", root/"qa", max_attempts=0,
                                        signature=lambda *_: "fixed", synth=lambda *_: None)
                    self.assertEqual(result["status"], status)
                    self.assertEqual((root/"qa"/"accepted").exists(), status == "PASS")
                    if english != head:
                        self.assertEqual(decode.call_count, 1)
                    if status == "PASS":
                        attempts = [entry["attempts"][0] for entry in result["history"]]
                        row = attempts[1]["qa"]["phrases"][0]
                        self.assertEqual(row["audio_context"]["previous_audio_sha256"], attempts[0]["audio_sha256"])
                        self.assertEqual(row["audio_context"]["observed_transcript"], mixed)
                        self.assertEqual(row["observed_transcript"], target)
                        self.assertEqual(row["edits"], [])
                        self.assertEqual(decode.call_count, 3)
                        # English head span declares English; the mixed-window
                        # and isolated Hindi decodes stay unprompted (no kwargs).
                        self.assertTrue(all(len(call.args)==2 for call in decode.call_args_list))
                        self.assertEqual(decode.call_args_list[0].kwargs, {"language": "English"})
                        self.assertTrue(all(not call.kwargs for call in decode.call_args_list[1:]))

    def test_particle_clause_context_after_multiword_english_phrase(self):
        # Probe 51146374279: 'loud noise whip' + 'की ...' decoded isolated as
        # कि. The context window must generalize past two-word spans.
        import os
        import wave
        from unittest.mock import patch

        head = "loud noise whip"
        clause = "की अपने आप से टकराने से नहीं आती। यह"
        mixed = head + " " + clause
        isolated = clause.replace("की ", "कि ", 1)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs = []
            for n, text in enumerate((head, clause)):
                path = root/f"{n}.wav"
                with wave.open(str(path), "wb") as wav:
                    wav.setparams((1, 2, 16000, 0, "NONE", ""))
                    wav.writeframes(bytes(16000))
                inputs.append({"audio": str(path), "expected": text})
            with patch.dict(os.environ, STUDIO_HINGLISH_ASR_ENGINE="qwen3"), patch(
                    "src.narration_qwen_asr.transcribe",
                    side_effect=[(head, "English"), (mixed, "Hindi"), (clause, "Hindi")]) as decode:
                result = repair(inputs, root, "hinglish", root/"qa", max_attempts=0,
                                signature=lambda *_: "fixed", synth=lambda *_: None)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(decode.call_count, 3)
            self.assertEqual(decode.call_args_list[0].kwargs, {"language": "English"})
            self.assertTrue(all(not call.kwargs for call in decode.call_args_list[1:]))
            row = result["history"][1]["attempts"][0]["qa"]["phrases"][0]
            self.assertEqual(row["audio_context"]["overlap_words"], 3)
            self.assertEqual(row["audio_context"]["policy"], "previous_phrase_context_v2")
            self.assertEqual(row["observed_transcript"], clause)

    def test_only_defective_phrase_regenerated(self):
        result,calls=self.exercise()
        self.assertEqual(result["status"],"PASS")
        self.assertEqual(calls,[("ऊर्जा","hinglish")])
        self.assertFalse(result["speaker_identity_verified"])

    def test_unresolved_batch_rejected(self):
        result,calls=self.exercise(fail=True)
        self.assertEqual(result["status"],"REVIEW")
        self.assertEqual(result["unresolved"],[1])
        self.assertEqual(len(result["rejected_audio"]),1)
        self.assertEqual(result["rejected_audio"][0]["phrase_index"],1)
        self.assertEqual(len(calls),2)

    def test_transient_synthesis_failure_does_not_abort_remaining_budget(self):
        result,calls=self.exercise(transient_error=True)
        self.assertEqual(result["status"],"PASS")
        self.assertEqual(len(calls),2)
        self.assertEqual(result["history"][1]["attempts"][1]["stage"],"synthesis")
        self.assertEqual(result["history"][1]["attempts"][1]["error"],"RuntimeError")

    def test_changed_speaker_configuration_rejected(self):
        result,calls=self.exercise(bad_identity=True)
        self.assertEqual(result["status"],"REVIEW")
        self.assertEqual(len(calls),1)

    def test_hindi_fourth_candidate_still_requires_exact_lexical_evidence(self):
        from src.narration_phrase_qa import score
        expected="वह साफ विवरण रख सके।"
        observed_bad="वह साफ़ विवरण रख सकें।"
        observed_good="वह साफ़ विवरण रख सके।"
        for resolved in (False,True):
            with self.subTest(resolved=resolved), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                original=root/"original.wav"
                original.write_bytes(observed_bad.encode())
                calls=[]
                def synth(text,language,path):
                    self.assertEqual(text,expected)
                    calls.append(text)
                    path.write_bytes((observed_good if resolved and len(calls)==4 else observed_bad).encode())
                def inspect(phrases,model,language):
                    path=Path(phrases[0]["audio"])
                    row=score(phrases[0]["expected"],path.read_text(),language=language)
                    row.update(audio_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                               expected_sha256=hashlib.sha256(phrases[0]["expected"].encode()).hexdigest())
                    return {"engine":"local_faster_whisper","status":row["status"],"phrases":[row]}
                result=repair([{"audio":str(original),"expected":expected}],None,"hindi",root/"result",
                              max_attempts=4,synth=synth,signature=lambda *args:"fixed",inspector=inspect)
                self.assertEqual(len(calls),4)
                self.assertEqual(result["status"],"PASS" if resolved else "REVIEW")
                self.assertEqual((root/"result/accepted/manifest.json").is_file(),resolved)
                self.assertEqual(original.read_text(),observed_bad)

    def test_only_recurring_error_position_informs_synthesis_and_full_wav_must_pass(self):
        from src.narration_phrase_qa import score
        text="विद्युत पर चर्चा करते समय ज्ञात जानकारी और आगे जाँचने योग्य प्रश्नों को अलग रखना चाहिए।"
        for resolves in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                wav=root/"source.wav"
                wav.write_text(text.replace("विद्युत","विद्यत"))
                seen=[]
                def candidate(original,language,path,*,focus):
                    self.assertEqual(original,text)
                    seen.append(focus)
                    observed=text.replace("विद्युत","विद्यक") if len(seen)==1 else (
                        text if resolves else text.replace("विद्युत पर","विद्यपर"))
                    path.write_text(observed)
                    return {"focus":focus}
                def inspect(items,model,language):
                    self.assertEqual(items[0]["expected"],text)
                    path=Path(items[0]["audio"])
                    row=score(text,path.read_text(),language=language)
                    row.update(audio_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                               expected_sha256=hashlib.sha256(text.encode()).hexdigest())
                    return {"engine":"local_faster_whisper","status":row["status"],"phrases":[row]}
                result=repair([{"audio":str(wav),"expected":text}],None,"hinglish",root/"out",
                              synth=candidate,signature=lambda *args:"fixed",inspector=inspect,
                              target_repeated_errors=True,max_attempts=3)
                self.assertEqual(seen,[None,0] if resolves else [None,0,0])
                self.assertEqual(result["history"][0]["attempts"][2]["delivery"],{"focus":0})
                self.assertEqual(result["status"],"PASS" if resolves else "REVIEW")
                self.assertEqual((root/"out/accepted/manifest.json").exists(),resolves)

    def test_invalid_retry_budget(self):
        with self.assertRaises(ValueError):
            repair([],None,"english","unused",max_attempts=4)
        with self.assertRaises(ValueError):
            repair([],None,"hindi","unused",max_attempts=5)

    def test_production_fail_fast_preserves_rejection_and_never_accepts_uninspected_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            wav=root/"source.wav"
            wav.write_bytes(b"fixture")
            calls=[]
            def inspect(phrases,model,language):
                text=phrases[0]["expected"]
                calls.append(text)
                return {"status":"REVIEW","engine":"local_faster_whisper","phrases":[{
                    "status":"REVIEW","edits":[{"kind":"missing"}],"word_error_rate":1,
                    "audio_sha256":hashlib.sha256(Path(phrases[0]["audio"]).read_bytes()).hexdigest(),
                    "expected_sha256":hashlib.sha256(text.encode()).hexdigest()}]}
            result=repair([{"audio":str(wav),"expected":t} for t in ("first","second","third")],
                          None,"english",root/"result",max_attempts=1,
                          synth=lambda text,lang,path:path.write_bytes(b"fixture"),
                          signature=lambda *args:"fixed",inspector=inspect,stop_on_unresolved=True)
            self.assertEqual(calls,["first","first"])
            self.assertEqual(result["status"],"REVIEW")
            self.assertEqual(result["unresolved"],[0])
            self.assertEqual(result["uninspected"],[1,2])
            self.assertFalse((root/"result/accepted").exists())
            self.assertTrue((root/"result/rejected/0000.wav").is_file())
