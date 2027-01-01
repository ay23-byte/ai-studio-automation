import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

from src.narration_production_gate import (NarrationGate, _hindi_clause_parts,
                                           _phrase_qa_samples, _emit_phrase_annotations)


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

    def test_repair_failure_names_first_unresolved_expected_and_observed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            result={"status":"REVIEW","unresolved":[1],"uninspected":[],
                    "history":[
                        {"phrase_index":0,"attempts":[{"attempt":0,"qa":{"phrases":[
                            {"expected_transcript":"ठीक है।","observed_transcript":"ठीक है।"}]}}]},
                        {"phrase_index":1,"attempts":[{"attempt":0,"qa":{"phrases":[
                            {"expected_transcript":"यह rocket है।","observed_transcript":"यह रॉकेट है।"}]}}]}]}
            with patch("src.narration_production_gate.repair",return_value=result):
                with self.assertRaisesRegex(
                        ValueError,
                        r"unresolved_samples: \[1\] expected='यह rocket है।' observed='यह रॉकेट है।'"):
                    gate.repair_phrases([root/"bad.wav"]*2,["ठीक है।","यह rocket है।"])
            self.assertEqual(gate.report["unresolved_phrase_indices"],[1])

    def test_each_unresolved_phrase_gets_a_retrievable_annotation(self):
        # Run 51569346868: six unresolved phrases produced ONE combined
        # annotation, which GitHub truncated at 1024 characters — samples
        # [10]/[12]/[14]/[19] were unretrievable. Each phrase now emits its
        # own ::error workflow command, bounded under the cap.
        history=[{"phrase_index":i,"attempts":[{"attempt":0,"qa":{"phrases":[
            {"expected_transcript":"expected phrase transcript %d " % i * 6,
             "observed_transcript":"observed phrase transcript %d " % i * 6,
             "edits":[{"kind":"substitution","expected":"पंछी","observed":"पंची"}]}]}}]}
            for i in (0,6,10,12,14,19)]
        result={"status":"REVIEW","unresolved":[0,6,10,12,14,19],"uninspected":[],
                "history":history}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            with patch("src.narration_production_gate.repair",return_value=result):
                with patch("sys.stdout") as fake:
                    with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                        gate.repair_phrases([root/"bad.wav"]*6,["phrase %d." % i for i in range(6)])
        lines=[call.args[0] for call in fake.write.call_args_list
               if call.args and "::error title=Narration phrase QA::" in call.args[0]]
        self.assertEqual(len(lines),6)
        for line in lines:
            with self.subTest(line=line[:40]):
                self.assertLessEqual(len(line),1000)
                self.assertNotIn("%25", line.split("::",2)[-1].replace("%25",""))
        joined="\n".join(lines)
        self.assertIn("[12]", joined)
        self.assertIn("[19]", joined)
        self.assertIn("substitution:'पंछी'->'पंची'", joined)

    def test_emit_phrase_annotations_escapes_and_bounds(self):
        # A percent sign inside a workflow command must be %25-escaped, and
        # each command stays inside GitHub's 1024-character annotation cap.
        import contextlib, io
        buffer=io.StringIO()
        with contextlib.redirect_stdout(buffer):
            _emit_phrase_annotations(["[0] expected='50% rise' observed='50 प्रतिशत'"])
        out=buffer.getvalue()
        self.assertIn("50%25 rise", out)
        self.assertLessEqual(max(len(line) for line in out.splitlines()),1000)

    def test_sample_builder_bounds_and_fidelity(self):
        result={"history":[
            {"phrase_index":3,"attempts":[{"attempt":1,"qa":{"phrases":[
                {"expected_transcript":"e"*200,"observed_transcript":"o"*200,
                 "edits":[{"kind":"missing","expected":"t%d" % i} for i in range(10)]}]}}]},
            {"phrase_index":9,"attempts":[{"attempt":0,"qa":{"phrases":[]}}]},
        ]}
        samples=_phrase_qa_samples(result,[3,9],limit=10)
        self.assertEqual(len(samples),1)
        self.assertIn("[3]", samples[0])
        self.assertLessEqual(len(samples[0]),500)
        self.assertEqual(_phrase_qa_samples({"history":[]},[1],limit=10),[])
        self.assertEqual(_phrase_qa_samples(result,[3,9],limit=0),[])

    def test_short_programme_collects_all_failures_but_long_programme_stops(self):
        for count, expected_stop in ((8, False), (16, False), (80, False), (81, True)):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                gate=self.gate(root)
                unresolved=[3] if expected_stop else [3,7]
                uninspected=list(range(4,count)) if expected_stop else []
                result={"status":"REVIEW","unresolved":unresolved,"uninspected":uninspected}
                with patch("src.narration_production_gate.repair",return_value=result) as mock:
                    with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                        gate.repair_phrases([root/"bad.wav"]*count,["Light moves."]*count)
                    self.assertIs(mock.call_args.kwargs["stop_on_unresolved"], expected_stop)
                self.assertEqual(gate.report["unresolved_phrase_indices"],unresolved)
                self.assertEqual(gate.report["uninspected_phrase_count"],len(uninspected))

    def test_acceptance_collects_unresolved_positions_even_after_phrase_93(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"STUDIO_PN016_FULL_SCAN":"1"}):
            root=Path(tmp)
            gate=self.gate(root)
            result={"status":"REVIEW","unresolved":[93,254],"uninspected":[]}
            with patch("src.narration_production_gate.repair",return_value=result) as mock:
                with self.assertRaisesRegex(ValueError,"uninspected=0"):
                    gate.repair_phrases([root/"bad.wav"]*255,["Light moves."]*255)
                self.assertFalse(mock.call_args.kwargs["stop_on_unresolved"])
                self.assertEqual(gate.report["unresolved_phrase_indices"],[93,254])

    def test_long_hinglish_uses_distinct_original_text_deliveries(self):
        from src.narration_production_gate import synth_hindi_edge_candidate, _focus_parts
        from unittest.mock import AsyncMock
        from tools.narration_duration_acceptance import INDIC_REGRESSION
        from src.narration_phrase_qa import score
        phrase="विद्युत पर चर्चा करते समय ज्ञात जानकारी और आगे जाँचने योग्य प्रश्नों को अलग रखना चाहिए।"
        for language in ("hindi", "hinglish"):
            self.assertIn(phrase, INDIC_REGRESSION[language])
            for wrong in ("विद्यत पर","विद्यक पर","विद्यपर","पर"):
                self.assertEqual(score(phrase,phrase.replace("विद्युत पर",wrong),
                                       language=language)["status"],"REVIEW")
        with tempfile.TemporaryDirectory() as tmp, patch(
                "core.voice._synth_edge", new_callable=AsyncMock) as edge, patch(
                "core.voice._to_wav"), patch("core.voice._join") as join:
            for attempt,first in ((2, "विद्युत"), (3, "विद्युत पर चर्चा करते समय")):
                edge.reset_mock()
                detail=synth_hindi_edge_candidate(phrase,"hi-IN-MadhurNeural",attempt,
                                                  Path(tmp)/"voice.wav",focus=0)
                parts=[c.args[0] for c in edge.await_args_list]
                self.assertEqual(parts[0],first)
                self.assertEqual(" ".join(parts),phrase)
                self.assertEqual(detail["part_words"],[len(p.split()) for p in parts])
            self.assertEqual(join.call_count,2)
        for index in (None, -1, 500, True):
            self.assertEqual(_focus_parts(phrase,index),[phrase])
        for text in (phrase.replace(" पर","  पर"),"a-b c d e f", "विद्युत पर"):
            self.assertEqual(_focus_parts(text,0),[text])
        self.assertEqual(_focus_parts("आज हम प्रकाश का अध्ययन करते हैं।",2),
                         ["आज हम","प्रकाश","का अध्ययन करते हैं।"])

    def test_focus_edge_isolation_and_latin_clause_parts(self):
        from src.narration_production_gate import _focus_parts, _latin_clause_parts, synth_hindi_edge_candidate
        from unittest.mock import AsyncMock
        # Run 51315846920: recurrently dropped phrase-final "up" (len 2) could
        # never be focus-isolated, so attempt 2 duplicated attempt 0. Edge
        # words now isolate as a two-part split; interior shorts stay refused.
        final = "The balance between gravity and speed keeps them up."
        self.assertEqual(_focus_parts(final, 8),
                         ["The balance between gravity and speed keeps them", "up."])
        leading = "Up the balance between gravity and speed keeps them."
        self.assertEqual(_focus_parts(leading, 0),
                         ["Up", "the balance between gravity and speed keeps them."])
        interior_short = "The balance up gravity and speed keeps them flying."
        self.assertEqual(_focus_parts(interior_short, 2), [interior_short])
        self.assertEqual(_focus_parts(final, 3),
                         ["The balance between", "gravity", "and speed keeps them up."])
        # Latin clause split for attempt-3 recovery inside Indic productions.
        comma = "The balance between gravity, and speed, keeps the satellite up in orbit."
        self.assertEqual(_latin_clause_parts([comma]),
                         ["The balance between gravity,", "and speed, keeps the satellite up in orbit."])
        self.assertEqual(" ".join(_latin_clause_parts([comma])), comma)
        self.assertEqual(_latin_clause_parts(["Short sentence here."]), ["Short sentence here."])
        no_comma = "The balance between gravity and speed keeps them up in orbit."
        self.assertEqual(_latin_clause_parts([no_comma]), [no_comma])
        # Attempt 3 routes Latin sources to the Latin splitter (mocked synth).
        with tempfile.TemporaryDirectory() as tmp, patch(
                "core.voice._synth_edge", new_callable=AsyncMock) as edge, patch(
                "core.voice._to_wav"), patch("core.voice._join") as join:
            detail = synth_hindi_edge_candidate(comma, "hi-IN-MadhurNeural", 3, Path(tmp) / "voice.wav")
            parts = [c.args[0] for c in edge.await_args_list]
            self.assertEqual(" ".join(parts), comma)
            self.assertEqual(parts[0], "The balance between gravity,")
            self.assertEqual(join.call_count, 1)

    def test_focus_parts_short_phrases(self):
        # Hinglish probe 51334311153: a 4-word English phrase ("An exact
        # opposite wave.") could never focus-isolate its recurrently misheard
        # final word under the old >=5-word guard. Two-word phrases still
        # refuse; candidates must still pass whole-phrase ASR.
        from src.narration_production_gate import _focus_parts
        self.assertEqual(_focus_parts("An exact opposite wave.", 3),
                         ["An exact opposite", "wave."])
        self.assertEqual(_focus_parts("Light moves.", 1), ["Light moves."])
        self.assertEqual(_focus_parts("Light moves fast.", 2),
                         ["Light moves", "fast."])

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
                self.assertEqual(kwargs["max_attempts"],4)
                signature=kwargs["signature"](sentence,language)
                kwargs["synth"](sentence,language,root/"first.wav")
                kwargs["synth"](sentence,language,root/"first.wav")
                self.assertEqual(signature,kwargs["signature"](sentence,language))
                return {"status":"REVIEW"}
            with patch("src.narration_production_gate.repair",side_effect=fake_repair), patch("core.voice._synth_edge",new_callable=AsyncMock) as synth, patch("core.voice._to_wav"):
                with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                    gate.repair_phrases([root/"original.wav"],[sentence])
                self.assertEqual([call.args[:4] for call in synth.await_args_list],[
                    (sentence,"hi-IN-MadhurNeural","-6%","+0Hz"),
                    (sentence,"hi-IN-MadhurNeural","+0%","+0Hz")])

    def test_hindi_second_retry_synthesizes_complete_sentences_with_valid_rate(self):
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            gate.engine="edge"
            gate.language="hindi"
            gate.edge_voice="hi-IN-MadhurNeural"
            text="प्रकाश चलता है। हम तारों को देखते हैं।"
            def fake_repair(phrases, model, language, destination, **kwargs):
                self.assertEqual(phrases[0]["expected"],text)
                candidate=root/"candidate.wav"
                kwargs["synth"](text,language,candidate)
                kwargs["synth"](text,language,candidate)
                return {"status":"REVIEW"}
            with patch("src.narration_production_gate.repair",side_effect=fake_repair), patch(
                    "core.voice._synth_edge",new_callable=AsyncMock) as synth, patch(
                    "core.voice._to_wav"), patch("core.voice._join") as join:
                with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                    gate.repair_phrases([root/"original.wav"],[text])
            self.assertEqual([c.args[:4] for c in synth.await_args_list],[
                (text,"hi-IN-MadhurNeural","-6%","+0Hz"),
                ("प्रकाश चलता है।","hi-IN-MadhurNeural","+0%","+0Hz"),
                ("हम तारों को देखते हैं।","hi-IN-MadhurNeural","+0%","+0Hz")])
            join.assert_called_once()

    def test_archived_five_minute_sentences_now_have_real_clause_recovery(self):
        pairs = [
            ("विद्युत की विचारपूर्ण समीक्षा में यह जाँचना शामिल है", "कि हमने प्रमाण की सही व्याख्या की है या नहीं।"),
            ("ध्वनि को समझने के लिए पहले ध्यान से निरीक्षण करें", "और अपने अनुभव को स्पष्ट शब्दों में लिखें।"),
            ("तरंगों के अध्ययन में अपने नोट्स को तार्किक क्रम में रखें", "और सभी विवरण फिर से जाँचें।"),
            ("चुंबकों की विचारपूर्ण समीक्षा में यह जाँचना शामिल है", "कि हमने प्रमाण की सही व्याख्या की है या नहीं।"),
        ]
        for left,right in pairs:
            original=left+" "+right
            self.assertEqual(_hindi_clause_parts([original]),[left,right])
            self.assertEqual(" ".join(_hindi_clause_parts([original])),original)
        # Do not split noun coordination that only looks like a clause.
        for text in ("हम ध्यान से लंबी पुस्तक और छोटी कहानी का अध्ययन करते हैं।",
                     "वह कहता है कि सीखे।"):
            self.assertEqual(_hindi_clause_parts([text]),[text])

    def test_last_edge_delivery_never_repeats_unsplit_minus_six(self):
        from src.narration_production_gate import synth_hindi_edge_candidate
        from unittest.mock import AsyncMock
        voice = "hi-IN-MadhurNeural"
        with tempfile.TemporaryDirectory() as tmp, patch(
                "core.voice._synth_edge", new_callable=AsyncMock) as edge, patch(
                "core.voice._to_wav"), patch("core.voice._join") as join:
            for i in range(4):
                synth_hindi_edge_candidate("energy", voice, i, Path(tmp)/"candidate.wav")
            self.assertEqual([c.args[2] for c in edge.await_args_list], ["-6%", "+0%", "-18%", "-12%"])
            join.assert_not_called()
            phrase = "तो उदाहरण या व्याख्या चुनने से पहले उसका प्रश्न ध्यान से सुनें।"
            synth_hindi_edge_candidate(phrase, voice, 3, Path(tmp)/"candidate.wav")
            parts = [c.args[0] for c in edge.await_args_list[4:]]
            self.assertEqual(parts, ["तो उदाहरण या व्याख्या चुनने से पहले", "उसका प्रश्न ध्यान से सुनें।"])
            self.assertEqual(" ".join(parts), phrase)
            join.assert_called_once()

    def test_final_hindi_retry_uses_complete_natural_clause_text(self):
        from unittest.mock import AsyncMock
        first="गति का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।"
        second="ऊष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।"
        original=first+" "+second
        intended=["गति का अध्ययन करते समय", "निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।",
                  "ऊष्मा के अवलोकनों का साफ विवरण रखें","ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।"]
        self.assertEqual(_hindi_clause_parts([first,second]),intended)
        self.assertEqual(" ".join(intended),original)
        self.assertEqual(_hindi_clause_parts(["वह पढ़ता है ताकि सीखे।"]),["वह पढ़ता है ताकि सीखे।"])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            gate.engine="edge"
            gate.language="hindi"
            gate.edge_voice="hi-IN-MadhurNeural"
            def fake_repair(phrases, model, language, destination, **kwargs):
                self.assertEqual(phrases[0]["expected"],original)
                self.assertEqual(kwargs["max_attempts"],4)
                identity=kwargs["signature"](original,language)
                candidate=root/"candidate.wav"
                for _ in range(4):
                    kwargs["synth"](original,language,candidate)
                self.assertEqual(identity,kwargs["signature"](original,language))
                with self.assertRaisesRegex(ValueError,"repair exhausted"):
                    kwargs["synth"](original,language,candidate)
                return {"status":"REVIEW"}
            with patch("src.narration_production_gate.repair",side_effect=fake_repair), patch(
                    "core.voice._synth_edge",new_callable=AsyncMock) as synth, patch(
                    "core.voice._to_wav"), patch("core.voice._join") as join:
                with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                    gate.repair_phrases([root/"original.wav"],[original])
            calls=[c.args[:4] for c in synth.await_args_list]
            self.assertEqual([c[0] for c in calls],[original,first,second,first,second,*intended])
            self.assertEqual([c[2] for c in calls],["-6%","+0%","+0%","-18%","-18%","-6%","-6%","-6%","-6%"])
            self.assertTrue(all(c[1]=="hi-IN-MadhurNeural" and c[3]=="+0Hz" for c in calls))
            self.assertEqual(join.call_count,3)
            self.assertEqual(gate.report["repair_max_attempts"],4)
            self.assertEqual(gate.report["repair_status"],"REVIEW")

    def test_chatterbox_regeneration_uses_distinct_delivery_and_exact_sentences(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            gate.engine="chatterbox"
            original="When studying air, observe carefully. Keep a clear record."
            def fake_repair(phrases, model, language, destination, **kwargs):
                self.assertEqual(phrases[0]["expected"],original)
                self.assertEqual(kwargs["max_attempts"],3)
                identity=kwargs["signature"](original,language)
                candidate=root/"candidate.wav"
                kwargs["synth"](original,language,candidate)
                kwargs["synth"](original,language,candidate)
                kwargs["synth"](original,language,candidate)
                self.assertEqual(identity,kwargs["signature"](original,language))
                return {"status":"REVIEW"}
            with patch("src.narration_production_gate.repair",side_effect=fake_repair), patch(
                    "core.voice._chatterbox_phrase_signature",return_value="fixed-identity"), patch(
                    "core.voice._synth_chatterbox") as synth, patch("core.voice._join") as join:
                with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                    gate.repair_phrases([root/"original.wav"],[original])
            self.assertEqual([c.args[0] for c in synth.call_args_list],[
                original,"When studying air, observe carefully.","Keep a clear record.",
                "When studying air, observe carefully.","Keep a clear record."])
            self.assertEqual([c.kwargs["repair_cfg_weight"] for c in synth.call_args_list],
                             [.50,.65,.65,.40,.40])
            self.assertEqual(join.call_count,2)

    def test_english_final_retry_changes_the_repeated_onset_without_dropping_words(self):
        from src.narration_production_gate import _english_clause_parts
        from tools.narration_duration_acceptance import HISTORICAL_REGRESSION
        first, second = HISTORICAL_REGRESSION["english"]
        source = first + " " + second
        parts = ["When studying water,", first.split(", ", 1)[1], second]
        self.assertEqual(" ".join(parts), source)
        unchanged = ["When ready, begin.", "If this works, continue.", "Water, air and light."]
        self.assertEqual(_english_clause_parts(unchanged), unchanged)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gate = self.gate(root)
            gate.engine = "chatterbox"
            def run(phrases, model, language, destination, **kwargs):
                self.assertEqual(phrases[0]["expected"], source)
                self.assertEqual(kwargs["max_attempts"], 3)
                for _ in range(3):
                    detail = kwargs["synth"](source, language, root/"candidate.wav")
                self.assertEqual(detail["part_words"], [len(p.split()) for p in parts])
                return {"status": "REVIEW"}
            with patch("src.narration_production_gate.repair", side_effect=run), patch(
                    "core.voice._synth_chatterbox") as synth, patch("core.voice._join") as join:
                with self.assertRaisesRegex(ValueError, "phrase QA failed"):
                    gate.repair_phrases([root/"original.wav"], [source])
            self.assertEqual([call.args[0] for call in synth.call_args_list], [source, first, second, *parts])
            self.assertEqual(len(join.call_args.args[0]), 3)
            self.assertEqual(join.call_args.args[2], root/"candidate.wav")

    def test_hinglish_final_repair_has_natural_clause_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            gate=self.gate(root)
            gate.engine="chatterbox"
            gate.language="hinglish"
            first="the sky को समझने वाला विद्यार्थी सटीक प्रश्न पूछ सकता है"
            second="और बता सकता है कि प्रमाण उसका उत्तर कैसे देंगे।"
            original=first+" "+second
            self.assertEqual(_hindi_clause_parts([original]),[first,second])
            def fake_repair(phrases, model, language, destination, **kwargs):
                self.assertEqual(kwargs["max_attempts"],3)
                candidate=root/"candidate.wav"
                for _ in range(3):
                    kwargs["synth"](phrases[0]["expected"],language,candidate)
                return {"status":"REVIEW"}
            with patch("src.narration_production_gate.repair",side_effect=fake_repair), patch(
                    "core.voice._chatterbox_phrase_signature",return_value="fixed-identity"), patch(
                    "core.voice._synth_chatterbox") as synth, patch("core.voice._join") as join:
                with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                    gate.repair_phrases([root/"original.wav"],[original])
            self.assertEqual([c.args[0] for c in synth.call_args_list],[original,original,first,second])
            self.assertEqual(join.call_count,1)
            self.assertEqual(gate.report["repair_max_attempts"],3)

    def test_chatterbox_override_preserves_voice_and_text(self):
        from core.voice import _synth_chatterbox
        import sys
        output=Mock()
        class Model:
            sr=24000
            def generate(self, text, *, language_id, cfg_weight, exaggeration, audio_prompt_path):
                self.args=(text,language_id,cfg_weight,exaggeration,audio_prompt_path)
                return output
        model=Model()
        with patch("core.voice._get_chatterbox",return_value=model), patch(
                "core.voice._chatterbox_reference_audio",return_value=Path("reference.wav")), patch.dict(
                sys.modules,{"torchaudio":SimpleNamespace(save=Mock())}):
            _synth_chatterbox("Light moves.","english",Path("unused.wav"),
                              repair_cfg_weight=.65,repair_exaggeration=.40)
            self.assertEqual(model.args,("Light moves.","en",.65,.40,"reference.wav"))
            for args in ({"repair_cfg_weight":.65}, {"repair_cfg_weight":.90,"repair_exaggeration":.4}):
                with self.assertRaises(ValueError):
                    _synth_chatterbox("Light moves.","english",Path("unused.wav"),**args)

    def test_edge_reference_voice_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("core.voice._LAST_EDGE_VOICE","hi-IN-MadhurNeural"), patch.dict("os.environ",{"STUDIO_SPEAKER_REFERENCE_VOICE":"hi-IN-SwaraNeural"}):
                with self.assertRaisesRegex(ValueError,"Reference voice must match"):
                    NarrationGate(tmp,"hindi","edge")

    def test_other_edge_languages_and_robotic_provider_rejected(self):
        for language,engine in (("english","edge"),("hinglish","edge"),("hindi","espeak-ng")):
            with self.assertRaises(ValueError):
                NarrationGate(".",language,engine)

    def test_hinglish_edge_requires_fixed_voice_decoder_and_bounded_repairs(self):
        from core.voice import _edge_voice_candidates
        import os
        voice = "hi-IN-MadhurNeural"
        with tempfile.TemporaryDirectory() as tmp:
            reference = Path(tmp)/"reference.wav"
            reference.write_bytes(b"speaker")
            env = dict(TTS_VOICE=voice, STUDIO_SPEAKER_REFERENCE_VOICE=voice,
                       STUDIO_HINGLISH_EDGE_POLICY="madhur-mixed-v3",
                       STUDIO_HINDI_TTS_PRONUNCIATION_POLICY="nasal-mark",
                       STUDIO_HINGLISH_ASR_ENGINE="qwen3", STUDIO_LOCAL_QWEN_ASR_MODEL=tmp,
                       STUDIO_LOCAL_SPEAKER_MODEL=tmp, STUDIO_SPEAKER_REFERENCE=str(reference),
                       STUDIO_SPEAKER_REFERENCE_SHA256=hashlib.sha256(b"speaker").hexdigest())
            with patch.dict(os.environ, env), patch("core.voice._LAST_EDGE_VOICE", voice):
                self.assertEqual(_edge_voice_candidates("hinglish","male"), [voice])
                for key in ("TTS_VOICE","STUDIO_SPEAKER_REFERENCE_VOICE","STUDIO_HINGLISH_ASR_ENGINE",
                            "STUDIO_HINGLISH_EDGE_POLICY","STUDIO_HINDI_TTS_PRONUNCIATION_POLICY"):
                    with patch.dict(os.environ,{key:""}), self.assertRaises(ValueError):
                        NarrationGate(tmp,"hinglish","edge")
                gate = NarrationGate(tmp,"hinglish","edge")
                self.assertEqual(gate.report["reference_voice"], voice)
                sentence = "the sky को समझें।"
                def fake_repair(phrases, model, language, dest, **kwargs):
                    self.assertEqual(phrases[0]["expected"], sentence)
                    self.assertEqual(kwargs["max_attempts"], 3)
                    for _ in range(3):
                        kwargs["synth"](sentence,language,Path(tmp)/"candidate.wav")
                    with patch.dict(os.environ,{"STUDIO_HINGLISH_EDGE_POLICY":""}), self.assertRaises(ValueError):
                        kwargs["signature"](sentence,language)
                    return {"status":"REVIEW"}
                with patch("src.narration_production_gate.repair",side_effect=fake_repair), patch(
                        "src.narration_production_gate.synth_hindi_edge_candidate") as candidate:
                    with self.assertRaisesRegex(ValueError,"phrase QA failed"):
                        gate.repair_phrases([Path(tmp)/"original.wav"], [sentence])
                    self.assertEqual([c.args[:3] for c in candidate.call_args_list],
                                     [(sentence,voice,i) for i in (1,2,3)])


class NarrationQAEvidencePublicationTests(unittest.TestCase):
    """Audit 01: the gate's verdict was written to a randomized temp directory
    while the production scorecard and the package audit look for
    qa/narration_qa.json — which nothing ever wrote. Live confirmation: General
    Shorts run 51987544626 forfeits natural_voiceover as "unmeasured: no
    narration QA report provided" (15 of 100 points) even though the same build's
    strict_narration_qa reports repair_status PASS with zero unresolved phrases.
    """

    def _gate(self, root, report):
        gate = NarrationGate.__new__(NarrationGate)
        gate.root = Path(root)
        gate.report = report
        return gate

    def _passing(self):
        return {"status": "TECHNICAL_PASS", "repair_status": "PASS",
                "unresolved_phrase_indices": [], "uninspected_phrase_count": 0,
                "speaker_status": "MATCH", "mastering_status": "TECHNICAL_PASS",
                "audio_sha256": "deadbeef"}

    def test_report_reaches_the_path_the_scorecard_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "narration-qa-random"
            root.mkdir()
            path = self._gate(root, self._passing()).publish_report()
            self.assertEqual(path, Path(tmp) / "qa" / "narration_qa.json")
            self.assertTrue(path.is_file())
            from core.production_package import _load_first_json
            loaded = _load_first_json(Path(tmp), "narration_qa.json", "qa/narration_qa.json")
            self.assertIsNotNone(loaded, "the scorecard's own loader must find the report")
            self.assertEqual(loaded["status"], "PASS")

    def test_gate_vocabulary_is_mapped_not_invented(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "narration-qa-x"
            root.mkdir()
            summary = json.loads(self._gate(root, self._passing()).publish_report()
                                 .read_text(encoding="utf-8"))
            # Raw tokens survive for audit; only contract fields are mapped.
            self.assertEqual(summary["technical_status"], "TECHNICAL_PASS")
            self.assertEqual(summary["speaker_gate_status"], "MATCH")
            self.assertEqual(summary["speaker_status"], "PASS")
            self.assertTrue(summary["human_listening_review_required"])
            from core.production_scorecard import _score_natural_voiceover
            earned, evidence = _score_natural_voiceover(summary)
            self.assertEqual(earned, 15.0, evidence)

    def test_both_vocabulary_mismatches_are_pinned(self):
        """Half one: the raw gate report is not merely penalised, it is not
        measured at all, because status "TECHNICAL_PASS" is outside the
        scorecard's {PASS, REVIEW, FAIL}. Half two: a mapped status with the raw
        "MATCH" speaker token still halves the category."""
        from core.production_scorecard import _score_natural_voiceover
        earned, evidence = _score_natural_voiceover(self._passing())
        self.assertIsNone(earned)
        self.assertIn("missing status", evidence)
        status_only = {**self._passing(), "status": "PASS", "word_error_rate": 0.0}
        earned, evidence = _score_natural_voiceover(status_only)
        self.assertEqual(earned, 7.5, evidence)

    def test_an_unfinished_gate_never_publishes_a_pass(self):
        """The mapping must not turn a REVIEW into a PASS."""
        cases = {
            "unresolved phrases": {**self._passing(), "status": "REVIEW",
                                   "repair_status": "REVIEW",
                                   "unresolved_phrase_indices": [6, 8, 12, 16]},
            "speaker mismatch": {**self._passing(), "speaker_status": "REVIEW"},
            "no repair run": {k: v for k, v in self._passing().items() if k != "repair_status"}
                             | {"status": "REVIEW"},
            "mastering open": {**self._passing(), "mastering_status": "REVIEW"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "narration-qa-y"
            root.mkdir()
            for name, report in cases.items():
                with self.subTest(case=name):
                    summary = json.loads(self._gate(root, report).publish_report()
                                         .read_text(encoding="utf-8"))
                    self.assertNotEqual(summary["status"], "PASS")
                    self.assertIsNone(summary["word_error_rate"])
                    self.assertEqual(summary["word_error_rate_basis"], "not_estimated")

    def test_finalize_publishes_only_after_every_check(self):
        import inspect
        source = inspect.getsource(NarrationGate.finalize)
        self.assertIn("publish_report", source)
        self.assertGreater(source.index("publish_report"), source.index("mastering_status"),
                           "publishing must happen only after mastering has passed")
