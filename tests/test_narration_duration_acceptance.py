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
import yaml
from pathlib import Path

from tools.narration_duration_acceptance import (LANGUAGES, MINUTES, ENGINES,
    aggregate, corpus, corpus_sentences, execute_case, verify_case, write, primary_asr_id,
    prepare_reference, provision_matrix_asr, provision_primary_asr, GENERAL_ASR, HINDI_ASR, HINDI_ASR_REVISION,
    QWEN_MODEL, QWEN_REVISION, QWEN_ID, DurationOutOfRange, resized_corpus,
    produce_duration_programme, MAX_DURATION_ATTEMPTS, INDIC_REGRESSION,
    HISTORICAL_REGRESSION, regression_key, verify_regression, valid_regression, verify_reference_lexical)


# Real CTranslate2 4.9.4 CLI usage from failed job 156241428451.
# It does NOT accept --load_as_float16; a mock that accepts every command
# would miss the exact failure seen after downloading the checkpoint.
CONVERTER_HELP = """usage: ct2-transformers-converter [-h] --model MODEL
 [--activation_scales ACTIVATION_SCALES] [--copy_files COPY_FILES [COPY_FILES ...]]
 [--revision REVISION] [--low_cpu_mem_usage] [--trust_remote_code] --output_dir OUTPUT_DIR
 [--vocab_mapping VOCAB_MAPPING] [--quantization {int8,int8_float32,int8_float16,int8_bfloat16,int16,float16,bfloat16,float32}]
 [--force] [--dry-run] [--report REPORT]"""


class DurationAcceptanceTests(unittest.TestCase):
    def test_all_cases_have_sized_nonempty_distinct_sentences(self):
        # Include the actual faster English calibration and both supported
        # rate boundaries; the original 150 WPM test missed the live failure.
        for language in LANGUAGES:
            for minutes in MINUTES:
                for rate in (58, 63.30449461911795, 65, 150, 208.08419038507535, 230, 260):
                    with self.subTest(language=language, minutes=minutes, rate=rate):
                        text = corpus(language, minutes, rate)
                        target = int(minutes*rate*.95)
                        self.assertLess(abs(len(text.split())-target), 24)
                        # Only a contiguous prefix is allowed, not cherry-picking
                        # around any difficult pronunciation.
                        self.assertEqual(text, " ".join(list(corpus_sentences(language))[:len(
                            re.split(r"(?<=[।!?])\s+|(?<=[.!?])\s+", text))]))
                        sentences = re.split(r"(?<=[।!?])\s+|(?<=[.!?])\s+", text)
                        self.assertEqual(len(sentences), len(set(sentences)))
                        # Production _speech_chunks groups complete sentences.
                        # Keep the conservative upper bound within the actual
                        # phrase-repair acceptance budget of 500 phrases.
                        self.assertLessEqual(len(sentences), 500)
        mixed = corpus("hinglish", 1, 150)
        self.assertRegex(mixed, r"[अ-ह]")
        self.assertRegex(mixed, r"[A-Za-z]")

    def test_mixed_script_boundaries_preserve_every_word_and_keep_phrase_budget(self):
        from core.voice import _sentences
        from src.narration_hindi_pronunciation import hinglish_phrases
        from src.narration_phrase_qa import score

        stress = list(INDIC_REGRESSION["hinglish"])
        parts = hinglish_phrases(stress)
        self.assertEqual(parts[0], stress[0])
        self.assertEqual(" ".join(parts[1:3]), stress[1])
        self.assertTrue(parts[2].startswith("तरंगें समझा रहे हैं "))
        self.assertEqual(parts[3:-8], stress[2:-4])
        self.assertEqual(parts[-8], "the Earth")
        self.assertEqual(" ".join(parts[-8:-6]), stress[-4])
        self.assertEqual(parts[-6], "the sky")
        self.assertEqual(" ".join(parts[-6:-4]), stress[-3])
        self.assertEqual(parts[-4], "energy")
        self.assertEqual(" ".join(parts[-4:-2]), stress[-2])
        self.assertEqual(" ".join(parts), " ".join(stress))
        self.assertEqual(parts[-2], "the sky")
        self.assertEqual(" ".join(parts[-2:]), stress[-1])
        for wrong in ("sky", "the ski", "दस्ताई", "दिस्काई", "तो स्काई", "दस काये"):
            self.assertEqual(score(parts[-2], wrong, language="hinglish")["status"], "REVIEW")
        self.assertEqual(hinglish_phrases(["हम the Earth को देखते हैं।", "Observe the sky."]),
                         ["हम", "the Earth", "को देखते हैं।", "Observe the sky."])
        prompt = "एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना आप the sky का वर्णन कैसे करेंगे।"
        pieces = hinglish_phrases([prompt])
        self.assertEqual(pieces, ["एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना", "आप",
                                  "the sky", "का वर्णन कैसे करेंगे।"])
        self.assertEqual(" ".join(pieces), prompt)
        for wrong in ("आ", ""):
            self.assertEqual(score("आप", wrong, language="hinglish")["status"], "REVIEW")
        for minutes in MINUTES:
            for rate in (58, 150, 208, 260):
                text = corpus("hinglish", minutes, rate)
                phrases = hinglish_phrases(_sentences(text))
                self.assertLessEqual(len(phrases), 500)
                self.assertTrue(all(phrases))
                self.assertEqual(" ".join(phrases), text)

    def test_failed_five_minute_inputs_reach_real_provider_boundary_unchanged(self):
        from core.voice import synthesise, NarrationIncompleteError
        from src.narration_phrase_qa import score
        from src.narration_hindi_pronunciation import HINGLISH_POLICY, HINGLISH_VOICE
        from tools.narration_duration_acceptance import HindiHistoricalVoiceScreen

        env = dict(TTS_ENGINE="edge", TTS_REQUIRE_ENGINE="edge", TTS_VOICE=HINGLISH_VOICE,
                   STUDIO_HINDI_TTS_PRONUNCIATION_POLICY="nasal-mark", TTS_PRONUNCIATION_MAP="{}")
        for language, index, expected in (
            ("hindi", 26, ["यदि कोई सहपाठी समय पर प्रश्न पूछे",
                           "तो उदाहरण या व्याख्या चुनने से पहले उसका प्रश्न ध्यान से सुनें।"]),
            ("hinglish", 34, ["energy",
                              "का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।"]),
        ):
            text = list(corpus_sentences(language))[index]
            self.assertIn(text, INDIC_REGRESSION[language])
            self.assertEqual(" ".join(expected), text)
            env["STUDIO_HINGLISH_EDGE_POLICY"] = HINGLISH_POLICY if language == "hinglish" else ""
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env), patch(
                    "core.voice._synth_all_edge", return_value=[]) as edge:
                with self.assertRaises(NarrationIncompleteError):
                    synthesise(text, Path(tmp), language=language, sentence_chunks=True)
                self.assertEqual(edge.call_args.args[0], expected)
            if language == "hindi":
                self.assertEqual(list(HindiHistoricalVoiceScreen.texts[-2:]), expected)
                self.assertEqual(score(expected[1], expected[1].replace("सुनें", "सुने"),
                                       language=language)["status"], "REVIEW")
            else:
                for wrong in ("ईनर्जी", "ऊर्जा", ""):
                    self.assertEqual(score(expected[0], wrong, language=language)["status"], "REVIEW")

    def test_nasal_topic_retains_verb_in_hindi_and_hinglish(self):
        from core.voice import _sentences, synthesise, NarrationIncompleteError
        from src.narration_hindi_pronunciation import (conditional_phrases, hinglish_phrases,
                                                       HINGLISH_VOICE, HINGLISH_POLICY)
        from tools.narration_duration_acceptance import HindiHistoricalVoiceScreen
        from src.narration_phrase_qa import score

        parts = ["कल्पना करें कि आप किसी छोटे विद्यार्थी को",
                 "तरंगें समझा रहे हैं और उसकी सहायता के लिए एक उपयोगी उदाहरण चुनिए।"]
        sentence = " ".join(parts)
        self.assertIn(parts[1], HindiHistoricalVoiceScreen.texts)
        for language, segment in (("hindi",conditional_phrases), ("hinglish",hinglish_phrases)):
            self.assertIn(sentence, INDIC_REGRESSION[language])
            for minutes in (15,20,30):
                script = corpus(language, minutes, 147)
                self.assertIn(sentence, script)
                chunks = segment(_sentences(script))
                self.assertEqual(" ".join(chunks), script)
                self.assertEqual(chunks.count(parts[1]), 1)
                self.assertLessEqual(len(chunks),500)
            self.assertEqual(segment([sentence]),parts)
            for wrong in ("तरंगे", "तरंग", "तरंगों", ""):
                self.assertEqual(score(parts[1],parts[1].replace("तरंगें",wrong),language=language)["status"], "REVIEW")
            for other in ("पदार्थ", "तरंगे", "तरंगों", "तरंगें_2"):
                unchanged=sentence.replace("तरंगें",other)
                self.assertEqual(segment([unchanged]),[unchanged])
            env = dict(TTS_ENGINE="edge", TTS_REQUIRE_ENGINE="edge", TTS_VOICE=HINGLISH_VOICE,
                       STUDIO_HINDI_TTS_PRONUNCIATION_POLICY="nasal-mark", TTS_PRONUNCIATION_MAP="{}",
                       STUDIO_HINGLISH_EDGE_POLICY=HINGLISH_POLICY if language=="hinglish" else "")
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,env), patch(
                    "core.voice._synth_all_edge", return_value=[]) as edge:
                with self.assertRaises(NarrationIncompleteError):
                    synthesise(sentence,Path(tmp),language=language,sentence_chunks=True)
                self.assertEqual(edge.call_args.args[0],parts)

    def test_hinglish_genitive_keeps_the_original_vowel_and_script(self):
        from src.narration_hindi_pronunciation import hinglish_phrases, hinglish_provider_text
        from src.narration_phrase_qa import score
        sentences = list(corpus_sentences("hinglish"))
        for index, english in ((108, "the Earth"), (181, "the sky")):
            sentence = sentences[index]
            self.assertIn(sentence, INDIC_REGRESSION["hinglish"])
            head, clause = hinglish_phrases([sentence])
            self.assertEqual(head, english)
            self.assertEqual(head + " " + clause, sentence)
            self.assertEqual(hinglish_provider_text(clause), clause)
            for wrong in ("कि ", ""):
                observed = clause.replace("की ", wrong, 1)
                self.assertEqual(score(clause, observed, language="hinglish")["status"], "REVIEW")

    def test_conditional_boundaries_preserve_all_durations_and_short_clauses(self):
        from core.voice import _sentences
        from src.narration_hindi_pronunciation import conditional_phrases
        unchanged = ["यदि बारिश हो तो लौटें।", "वह तो समय पर आता है।",
                     "अगर वह समय पर आए तो हम तो बात करेंगे।"]
        self.assertEqual(conditional_phrases(unchanged), unchanged)
        for minutes in MINUTES:
            for rate in (58, 150, 208, 260):
                text = corpus("hindi", minutes, rate)
                chunks = conditional_phrases(_sentences(text))
                self.assertLessEqual(len(chunks), 500)
                self.assertTrue(all(chunks))
                self.assertEqual(" ".join(chunks), text)

    def test_mixed_provider_spelling_never_changes_english_or_lexical_target(self):
        from src.narration_hindi_pronunciation import hinglish_provider_text
        from src.narration_phrase_qa import score
        mixed = list(corpus_sentences("hinglish"))[34]
        self.assertTrue(mixed.startswith("energy "))
        self.assertEqual(hinglish_provider_text(mixed), mixed.replace("energy", "एनर्जी"))
        for text in ("We study energy.", "energy", "energy_code को समझें।", "https://example.org/energy को देखें।",
                     "bioenergy पर ध्यान दें।", "ऊर्जा की बात करें।"):
            self.assertEqual(hinglish_provider_text(text), text)
        for error in ("ईनर्जी", "에너지", "ऊर्जा", ""):
            self.assertEqual(score(mixed, mixed.replace("energy", error), language="hinglish")["status"], "REVIEW")
        self.assertEqual(score(mixed, hinglish_provider_text(mixed), language="hinglish")["status"], "PASS")

    def test_every_plural_topic_uses_grammatical_case_without_removing_topics(self):
        hindi = list(corpus_sentences("hindi"))
        for direct, oblique in (("पौधे","पौधों"),("तारे","तारों"),("तरंगें","तरंगों"),
                                ("चुंबक","चुंबकों"),("पदार्थ","पदार्थों")):
            self.assertTrue(any(f"को {direct} समझा रहे" in line for line in hindi))
            self.assertTrue(any(f"{oblique} पर" in line for line in hindi))
            self.assertFalse(any(re.search(r"(?<!\S)"+direct+r" (?:को|के|का|की|पर|से|में)(?: |$)", line)
                                 for line in hindi))
        self.assertTrue(any("तरंगों पर" in line for line in hindi))
        self.assertTrue(any("तरंगें समझा रहे" in line for line in hindi))
        self.assertEqual(len(hindi),len(list(corpus_sentences("english"))))

    def test_reference_retries_actual_overlength_without_trimming(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            evidence=root/"evidence"
            evidence.mkdir()
            calls=[]
            def synth(text, folder, *, language):
                calls.append(text)
                folder.mkdir()
                wav=folder/"voice.wav"
                wav.write_bytes(text.encode())
                write(folder/"narration_synthesis_report.json",
                    {"actual_engine":"chatterbox","fallback_reason":None,
                     "text_sha256":hashlib.sha256(text.encode()).hexdigest(),
                     "audio_sha256":hashlib.sha256(wav.read_bytes()).hexdigest()})
                return wav,[]
            def probe(path):
                return {"duration_seconds":31.173 if len(calls)==1 else 6.5}
            result={}
            selected=prepare_reference("hinglish",root,evidence,"chatterbox",{},synth,probe,result)
            self.assertEqual(len(calls),2)
            self.assertLess(len(calls[1].split()),len(calls[0].split()))
            self.assertEqual(result["calibration_duration_seconds"],6.5)
            self.assertFalse(result["reference_candidates"][0]["selected"])
            self.assertTrue(result["reference_candidates"][1]["selected"])
            self.assertEqual((evidence/"reference.wav").read_bytes(),selected.read_bytes())
            self.assertEqual((evidence/"reference-candidates/01/reference.wav").read_bytes(),calls[0].encode())
            self.assertEqual((evidence/"reference_script.txt").read_text(),calls[1])
            self.assertEqual(result["reference_sha256"],hashlib.sha256(selected.read_bytes()).hexdigest())

    def test_actual_slow_reference_rejected_before_conditioning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);evidence=root/"evidence";evidence.mkdir()
            calls=[]
            def synth(text,folder,*,language):
                calls.append(text);folder.mkdir()
                audio=folder/"voice.wav";audio.write_bytes(text.encode())
                write(folder/"narration_synthesis_report.json",{"actual_engine":"chatterbox","fallback_reason":None,
                    "text_sha256":hashlib.sha256(text.encode()).hexdigest(),"audio_sha256":hashlib.sha256(audio.read_bytes()).hexdigest()})
                return audio,[]
            result={}
            with patch("tools.narration_duration_acceptance.verify_reference_lexical") as verify:
                def lexical(audio,timings,text,language,model,path):
                    path.mkdir();write(path/"qa.json",{"status":"PASS"});return True
                verify.side_effect=lexical
                selected=prepare_reference("hinglish",root,evidence,"chatterbox",{},synth,
                    lambda _:{"duration_seconds":23.769 if len(calls)==1 else 6.5},
                    result,reference_model="pinned")
            self.assertEqual(len(calls),2)
            self.assertAlmostEqual(result["reference_candidates"][0]["words_per_minute"],42.91303799066011)
            self.assertEqual(result["reference_candidates"][0]["rejection_reason"],"reference_pace_outside_budget")
            self.assertFalse(result["reference_candidates"][0]["selected"])
            self.assertEqual(result["reference_candidates"][1]["lexical_status"],"PASS")
            verify.assert_called_once()
            self.assertEqual(selected.read_bytes(),calls[1].encode())

    def test_reference_lexical_verifier_requires_real_full_phrase_hashes(self):
        import wave
        from src.narration_phrase_qa import score
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);audio=root/"reference.wav"
            with wave.open(str(audio),"wb") as wav:
                wav.setparams((1,2,16000,0,"NONE","not compressed"))
                wav.writeframes(b"\x01\x00"*32000)
            text="हम सीखते हैं। We learn."
            timings=[(0.,1.,"हम सीखते हैं।"),(1.,2.,"We learn.")]
            def recognize(phrases,model,language):
                rows=[]
                for item in phrases:
                    expected=item["expected"]
                    row=score(expected,expected,language=language)
                    row.update(audio_sha256=hashlib.sha256(Path(item["audio"]).read_bytes()).hexdigest(),
                               expected_sha256=hashlib.sha256(expected.encode()).hexdigest())
                    if wrong: row["edits"]=[{"kind":"substitution"}]
                    rows.append(row)
                return {"status":"PASS","engine":"local_qwen3_asr","asr_model":QWEN_ID,"phrases":rows}
            with patch("src.narration_phrase_qa.inspect_phrases",side_effect=recognize):
                for wrong in (False,True):
                    self.assertEqual(verify_reference_lexical(audio,timings,text,"hinglish","model",root/str(wrong)),not wrong)
                with self.assertRaisesRegex(ValueError,"entire script"):
                    verify_reference_lexical(audio,timings[:-1],text,"hinglish","model",root/"short")

    def test_reference_rejects_hash_or_provider_mismatch_without_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            evidence=root/"evidence"
            evidence.mkdir()
            def synth(text, folder, *, language):
                folder.mkdir()
                wav=folder/"voice.wav"
                wav.write_bytes(text.encode())
                write(folder/"narration_synthesis_report.json",
                      {"actual_engine":"chatterbox","fallback_reason":None,
                       "text_sha256":"wrong","audio_sha256":"wrong"})
                return wav,[]
            with self.assertRaisesRegex(ValueError,"wrong provider, voice, text or audio"):
                prepare_reference("hinglish",root,evidence,"chatterbox",{},synth,
                                  lambda _:{"duration_seconds":31},{})

    def test_early_corpus_failure_retains_calibration_and_diagnostics(self):
        def fake_synthesis(script, folder, *, language):
            folder.mkdir()
            ref = folder/"voice.wav"
            ref.write_bytes(b"fixture reference")
            write(folder/"narration_synthesis_report.json",
                  {"actual_engine": "chatterbox", "fallback_reason": None,
                   "text_sha256": hashlib.sha256(script.encode()).hexdigest(),
                   "audio_sha256": hashlib.sha256(ref.read_bytes()).hexdigest()})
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
            self.assertTrue((root/"evidence/production_calibration.wav").is_file())
            self.assertTrue((root/"evidence/production_calibration_report.json").is_file())
            self.assertGreater(result["production_calibration_words_per_minute"], 0)
            self.assertEqual(json.loads((root/"evidence/case_diagnostic.json").read_text()), result)
            self.assertEqual(json.loads((root/"case.json").read_text()), result)
            downloader.assert_not_called()

    def test_hindi_model_is_fixed_before_any_recognition(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root/"source"
            source.mkdir()
            downloader = Mock(return_value=str(source))
            tokenizer = SimpleNamespace(is_fast=True, backend_tokenizer=SimpleNamespace(
                save=lambda path: Path(path).write_text("{}")))
            loader = Mock(return_value=tokenizer)
            def convert(cmd, **kwargs):
                self.assertEqual(cmd[0], "ct2-transformers-converter")
                if cmd[1:] == ["--help"]:
                    self.assertEqual(kwargs, {"check": True, "timeout": 30,
                                             "capture_output": True, "text": True})
                    return SimpleNamespace(stdout=CONVERTER_HELP, stderr="")
                self.assertEqual(kwargs, {"check": True, "timeout": 1800})
                self.assertEqual({flag for flag in cmd[1:] if flag.startswith("--")},
                                 {"--model", "--output_dir", "--quantization", "--copy_files"})
                self.assertNotIn("--load_as_float16", cmd)
                self.assertEqual(cmd[cmd.index("--model")+1], str(source))
                output = Path(cmd[cmd.index("--output_dir")+1])
                output.mkdir()
                for name in ("model.bin", "config.json", "preprocessor_config.json"):
                    (output/name).write_bytes(b"test")
            with patch.dict(sys.modules, {"transformers": SimpleNamespace(AutoTokenizer=SimpleNamespace(from_pretrained=loader))}), patch(
                    "tools.narration_duration_acceptance.subprocess.run", side_effect=convert) as converter:
                result = provision_primary_asr("hindi", root, downloader)
                self.assertTrue((Path(result)/"tokenizer.json").is_file())
                downloader.assert_called_once_with(HINDI_ASR, revision=HINDI_ASR_REVISION,
                                                    allow_patterns=["*.json", "*.txt", "*.safetensors"])
                loader.assert_called_once_with(str(source), use_fast=True, local_files_only=True,
                                               trust_remote_code=False)
                downloader.reset_mock()
                for language in ("english", "hinglish"):
                    self.assertEqual(provision_primary_asr(language, root, downloader), str(source))
                self.assertEqual(converter.call_count, 2)
                self.assertEqual([call.args[0] for call in downloader.call_args_list], [GENERAL_ASR, QWEN_MODEL])
                self.assertEqual(downloader.call_args_list[1].kwargs,
                    {"revision":QWEN_REVISION, "allow_patterns":["*.json","*.safetensors","merges.txt"]})
                self.assertEqual(primary_asr_id("hinglish"), QWEN_ID)
                self.assertNotEqual(primary_asr_id("hindi"), primary_asr_id("english"))

    def test_hindi_conversion_failure_never_falls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            downloader = Mock(return_value=temp)
            with patch("tools.narration_duration_acceptance.subprocess.run", side_effect=[
                    SimpleNamespace(stdout=CONVERTER_HELP, stderr=""), RuntimeError("conversion failed")]):
                with self.assertRaisesRegex(RuntimeError, "conversion failed"):
                    provision_primary_asr("hindi", Path(temp), downloader)
            self.assertEqual(downloader.call_count, 1)

    def test_bad_converter_cli_fails_before_large_download(self):
        with tempfile.TemporaryDirectory() as temp:
            downloader = Mock()
            with patch("tools.narration_duration_acceptance.subprocess.run",
                       return_value=SimpleNamespace(stdout="usage: --model --output_dir", stderr="")) as run:
                with self.assertRaisesRegex(RuntimeError, "converter is incompatible"):
                    provision_primary_asr("hindi", Path(temp), downloader)
            downloader.assert_not_called()
            run.assert_called_once_with(["ct2-transformers-converter", "--help"],
                                        check=True, capture_output=True, text=True, timeout=30)

    def test_duration_workflow_gates_all_long_cases_on_real_preflight(self):
        config = yaml.safe_load((Path(__file__).resolve().parents[1]/
                                 ".github/workflows/narration-duration-acceptance.yml").read_text())
        jobs = config["jobs"]
        preflight, five, longer, verdict = jobs["preflight"], jobs["five_minute"], jobs["case"], jobs["aggregate"]
        self.assertEqual(preflight["strategy"]["matrix"]["minutes"], [1])
        self.assertNotIn("needs", preflight)
        self.assertNotIn("model_cache", jobs)
        # The actual shared-cache transport restored metadata only. A
        # matrix case must provision missing pinned shards on its runner;
        # neither cache-hit metadata nor cache availability is acceptance.
        self.assertEqual(preflight["env"]["STUDIO_QWEN_CACHE_ONLY"], "0")
        self.assertNotIn("runner.", json.dumps(preflight.get("env", {})))
        for stage in (preflight, five, longer):
            self.assertEqual(stage["env"]["STUDIO_PN016_FULL_SCAN"],"1")
            self.assertFalse(any("actions/cache" in step.get("uses", "") for step in stage["steps"]))
            case_step = next(step for step in stage["steps"]
                             if step.get("name") == "Run strict production narration for requested duration")
            self.assertEqual(case_step["env"]["HF_HUB_CACHE"],
                             "${{ runner.temp }}/pn016-model-hub")
            self.assertIn("tools.narration_duration_acceptance case", case_step["run"])
        self.assertEqual(five["strategy"]["matrix"]["minutes"], [5])
        self.assertEqual(five["needs"], "preflight")
        self.assertEqual(five["if"], "needs.preflight.result == 'success'")
        self.assertEqual(longer["needs"], ["preflight","five_minute"])
        self.assertEqual(longer["if"], "needs.preflight.result == 'success' && needs.five_minute.result == 'success'")
        self.assertEqual(preflight["steps"], five["steps"])
        self.assertEqual(preflight["env"], five["env"])
        self.assertFalse(five["strategy"]["fail-fast"])
        self.assertEqual(preflight["steps"], longer["steps"])
        self.assertEqual(preflight["env"], longer["env"])
        self.assertFalse(preflight["strategy"]["fail-fast"])
        self.assertFalse(longer["strategy"]["fail-fast"])
        self.assertEqual(longer["strategy"]["max-parallel"], 6)
        cases = [(language, minute) for job in (preflight, five, longer)
                 for language in job["strategy"]["matrix"]["language"]
                 for minute in job["strategy"]["matrix"]["minutes"]]
        self.assertEqual(len(cases), 18)
        self.assertEqual(set(cases), {(language, minute) for language in LANGUAGES for minute in MINUTES})
        self.assertEqual(set(verdict["needs"]), {"preflight", "five_minute", "case"})
        self.assertEqual(verdict["if"], "always()")
        gate = next(step for step in verdict["steps"] if step.get("name","").startswith("Require all 18"))
        self.assertIn("narration_duration_acceptance aggregate", gate["run"])
        self.assertIn('test "$PREFLIGHT_RESULT" = success', gate["run"])
        self.assertIn('test "$FIVE_MINUTE_RESULT" = success', gate["run"])
        self.assertIn('test "$MATRIX_RESULT" = success', gate["run"])
        self.assertEqual(config["permissions"], {"contents": "read"})
        load = next(step for step in longer["steps"] if step.get("name", "").startswith("Load same-run"))
        self.assertEqual(load["with"]["name"], "pn016-summary-hindi-1")
        self.assertEqual(load["if"], "matrix.language == 'hindi' && matrix.minutes != 1")
        self.assertIn("hindi-preflight/case.json", next(step["run"] for step in longer["steps"]
                            if step.get("name", "").startswith("Run strict")))

    def test_invalid_calibration_or_duration_refused(self):
        for language, minutes, rate in (("english", 2, 150), ("hindi", 1, 0), ("invalid", 1, 150)):
            with self.assertRaises(ValueError):
                corpus(language, minutes, rate)

    def fixture_row(self, language, minutes):
        row = {"language": language, "minutes": minutes, "status": "PASS",
                "provider": ENGINES[language], "duration_seconds": minutes*60,
                "primary_asr_model": primary_asr_id(language),
                "production_certified": False, "video_sync_verified": False,
                "lexical": "PASS", "speaker": "MATCH", "mastering": "TECHNICAL_PASS",
                "audio_sha256": hashlib.sha256(f"{language}-{minutes}".encode()).hexdigest()}
        if minutes==1 and language in HISTORICAL_REGRESSION:
            row[regression_key(language)]={"status":"PASS","scope":"historical_failure_regression_not_duration_acceptance",
                "text_sha256":hashlib.sha256(" ".join(HISTORICAL_REGRESSION[language]).encode()).hexdigest(),
                "audio_sha256":hashlib.sha256((language+" regression").encode()).hexdigest(),"duration_seconds":37.2,
                "lexical":"PASS","speaker":"MATCH","mastering":"TECHNICAL_PASS"}
        if language == "hinglish":
            row.update(hinglish_voice="hi-IN-MadhurNeural", hinglish_edge_policy="madhur-mixed-v3")
        if language == "hindi":
            row.update(hindi_selection={"voice": "hi-IN-MadhurNeural", "policy": "hindi-fixed-qwen-nasal-v4",
                                        "pronunciation_policy":"nasal-mark","asr_model":QWEN_ID,"recognition_language":"Hindi",
                                        "historical_stress_sha256":"b"*64},
                       hindi_qualification_sha256="a"*64)
        return row

    def test_english_stress_includes_the_exact_failed_five_minute_chunk(self):
        from core.voice import _speech_chunks
        from src.narration_phrase_qa import score
        chunk = " ".join(HISTORICAL_REGRESSION["english"])
        self.assertEqual(_speech_chunks(corpus("english", 5, 195.1703605689712))[25], chunk)
        self.assertEqual(_speech_chunks(chunk), [chunk])
        for wrong in ("The", "As", ""):
            self.assertEqual(score(chunk, chunk.replace("When", wrong), language="english")["status"], "REVIEW")
        row = self.fixture_row("english", 1)
        row["indic_regression"] = row.pop("english_regression")
        self.assertFalse(valid_regression(row, "english"))

    def test_regression_gate_cannot_be_claimed_without_actual_evidence(self):
        for language in HISTORICAL_REGRESSION:
            row=self.fixture_row(language,1)
            self.assertTrue(valid_regression(row,language))
            for key,value in (("status","FAIL"),("text_sha256","a"*64),("audio_sha256",""),
                              ("lexical","REVIEW"),("speaker","MISMATCH"),("mastering","REVIEW")):
                tampered=dict(row[regression_key(language)],**{key:value})
                self.assertFalse(valid_regression({regression_key(language):tampered},language))
            self.assertFalse(valid_regression({},language))

    def test_regression_archives_failure_and_does_not_ignore_it(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            evidence=root/"evidence";evidence.mkdir()
            result={}
            def synth(script,build,*,language):
                self.assertEqual(script," ".join(HISTORICAL_REGRESSION[language]))
                raise ValueError("real lexical failure")
            with self.assertRaisesRegex(ValueError,"real lexical failure"):
                verify_regression("hinglish",root,evidence,synth,None,result,{})
            self.assertEqual(result["indic_regression"]["status"],"FAIL")
            self.assertEqual(json.loads((evidence/"indic-regression"/"result.json").read_text())["status"],"FAIL")
            self.assertEqual((evidence/"indic-regression"/"script.txt").read_text()," ".join(HISTORICAL_REGRESSION["hinglish"]))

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
            failed_path = root/"pn016-summary-hinglish-20"/"case.json"
            write(failed_path, {"language":"hinglish","minutes":20,"status":"FAIL","error":"unresolved=[93, 121]"})
            verdict = aggregate(root)
            self.assertEqual(verdict["passed"], 17)
            self.assertEqual(verdict["status"], "FAIL")
            self.assertIn("unresolved=[93, 121]", [c.get("error") for c in verdict["cases"]])
            write(failed_path, self.fixture_row("hinglish",20))
            mixed = root/"pn016-summary-hinglish-5"/"case.json"
            for key, value in (("hinglish_voice","hi-IN-SwaraNeural"), ("hinglish_edge_policy",None),
                               ("provider","chatterbox")):
                write(mixed, dict(self.fixture_row("hinglish",5), **{key:value}))
                self.assertEqual(aggregate(root)["passed"], 17)
            write(mixed, self.fixture_row("hinglish",5))
            wrong_model = self.fixture_row("hindi", 1)
            wrong_model["primary_asr_model"] = GENERAL_ASR
            hindi_path = root/"pn016-summary-hindi-1"/"case.json"
            write(hindi_path, wrong_model)
            self.assertEqual(aggregate(root)["passed"], 12)
            write(hindi_path, self.fixture_row("hindi", 1))
            wrong_voice = self.fixture_row("hindi", 5)
            wrong_voice["hindi_selection"]["voice"] = "hi-IN-SwaraNeural"
            wrong_voice_path = root/"pn016-summary-hindi-5"/"case.json"
            write(wrong_voice_path, wrong_voice)
            self.assertEqual(aggregate(root)["passed"], 17)
            write(wrong_voice_path, self.fixture_row("hindi", 5))
            changed_provider = self.fixture_row("hindi", 5)
            changed_provider["provider"] = "chatterbox"
            write(wrong_voice_path, changed_provider)
            self.assertEqual(aggregate(root)["passed"], 17)
            write(wrong_voice_path, self.fixture_row("hindi", 5))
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

    @staticmethod
    def _duration_fixture_synth(calls, durations, *, bad_gate=None, bad_timing=False):
        def synth(script, build, *, language, **options):
            number = len(calls)
            calls.append(script)
            build.mkdir()
            audio = build/"voice.wav"
            audio.write_bytes(f"{number}|{script}".encode())
            sha = hashlib.sha256(audio.read_bytes()).hexdigest()
            report = {"actual_engine":"chatterbox", "requested_engine":"chatterbox",
                      "language":language, "fallback_reason":None,
                      "audio_sha256":sha, "text_sha256":hashlib.sha256(script.encode()).hexdigest(),
                      "chunk_count":1, "strict_narration_qa":{
                          "status":"TECHNICAL_PASS", "repair_status":"PASS",
                          "speaker_status":"MATCH", "mastering_status":"TECHNICAL_PASS",
                          "audio_sha256":sha}}
            if bad_gate:
                report["strict_narration_qa"].update(bad_gate)
            write(build/"narration_synthesis_report.json",report)
            gate = build/"narration-qa-test"
            gate.mkdir()
            write(gate/"gate.json", report["strict_narration_qa"])
            return audio, [(0, durations[number], "incorrect text" if bad_timing else script)]
        return synth

    def test_real_english_44_45_second_failure_resizes_entire_prefix_and_rechecks(self):
        # Actual run 50742948273: calibration 160.435 WPM, 155 words,
        # full strict QA PASS, final audio length 44.45s after repair.
        initial = corpus("english", 1, 160.43507817811013)
        self.assertEqual(len(initial.split()),155)
        next_script = resized_corpus("english",1,initial,44.45,[initial])
        self.assertTrue(next_script.startswith(initial+" "))
        self.assertLess(abs(len(next_script.split())-155*60/44.45),12)
        calls = []
        durations = [44.45, 59.0]
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); evidence=root/"evidence"; evidence.mkdir()
            result={}
            synth=self._duration_fixture_synth(calls,durations)
            original_verify = verify_case
            with patch("tools.narration_duration_acceptance.verify_case", wraps=original_verify) as verify:
                produce_duration_programme("english",1,root,evidence,initial,synth,
                    lambda _:{"duration_seconds":durations[len(calls)-1]},result,{})
                self.assertEqual(verify.call_count,2)
            self.assertEqual(calls,[initial,next_script])
            self.assertEqual(result["duration_seconds"],59.0)
            self.assertEqual(result["script_words"],len(next_script.split()))
            self.assertEqual([row["status"] for row in result["duration_attempts"]],
                             ["DURATION_MISMATCH","PASS"])
            self.assertEqual((evidence/"script.txt").read_text(),next_script)
            rejected=evidence/"duration-attempts"/"01"
            self.assertTrue((rejected/"voice.wav").is_file())
            self.assertTrue((rejected/"narration-qa-test"/"gate.json").is_file())
            self.assertTrue((evidence/"duration-attempts"/"02"/"narration-qa-test"/"gate.json").is_file())
            self.assertEqual(result["audio_sha256"],hashlib.sha256((evidence/"voice.wav").read_bytes()).hexdigest())

    def test_only_duration_mismatch_can_retry_never_bad_lexical_speaker_or_timing(self):
        for bad_gate, bad_timing in (({"repair_status":"REVIEW"},False),
                                     ({"speaker_status":"REVIEW"},False),
                                     ({"mastering_status":"REVIEW"},False),
                                     (None,True)):
            with self.subTest(bad_gate=bad_gate,bad_timing=bad_timing), tempfile.TemporaryDirectory() as temp:
                root=Path(temp); evidence=root/"evidence"; evidence.mkdir()
                calls=[]; result={}
                synth=self._duration_fixture_synth(calls,[44.45],bad_gate=bad_gate,bad_timing=bad_timing)
                with self.assertRaises(ValueError) as error:
                    produce_duration_programme("english",1,root,evidence,corpus("english",1,160.435),
                                               synth,lambda _:{"duration_seconds":44.45},result,{})
                self.assertNotIsInstance(error.exception,DurationOutOfRange)
                self.assertEqual(len(calls),1)
                self.assertEqual(result["duration_attempts"][0]["status"],"FAIL")
                self.assertFalse((evidence/"voice.wav").exists())

    def test_duration_recovery_bounded_and_never_accepts_rejected_audio(self):
        calls=[]; durations=[44.45]*MAX_DURATION_ATTEMPTS
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); evidence=root/"evidence"; evidence.mkdir()
            result={}
            with self.assertRaises(DurationOutOfRange):
                produce_duration_programme("english",1,root,evidence,corpus("english",1,160.435),
                    self._duration_fixture_synth(calls,durations),
                    lambda _:{"duration_seconds":44.45},result,{})
            self.assertEqual(len(calls),MAX_DURATION_ATTEMPTS)
            self.assertEqual(len(set(calls)),MAX_DURATION_ATTEMPTS)
            self.assertTrue(all(b.startswith(a+" ") for a,b in zip(calls,calls[1:])))
            self.assertFalse((evidence/"voice.wav").exists())
            self.assertTrue(all(row["status"]=="DURATION_MISMATCH" for row in result["duration_attempts"]))

    def test_overshoot_resized_by_whole_sentences_and_30_minute_cap_preserved(self):
        for minutes, measured in ((1,72.0),(30,1801.0)):
            initial=corpus("english",minutes,150)
            candidate=resized_corpus("english",minutes,initial,measured,[initial])
            self.assertTrue(initial.startswith(candidate+" "))
            self.assertNotEqual(initial,candidate)
        with self.assertRaisesRegex(ValueError,"already meets"):
            resized_corpus("english",1,corpus("english",1,150),60,[])

    def test_hinglish_acceptance_rejects_wrong_primary_asr(self):
        with tempfile.TemporaryDirectory() as temp:
            audio=Path(temp)/"voice.wav"
            audio.write_bytes(b"fixture")
            script="light को समझें।"
            d=hashlib.sha256(audio.read_bytes()).hexdigest()
            report={"actual_engine":"edge","requested_engine":"edge","language":"hinglish",
                    "voice":"hi-IN-MadhurNeural","configured_voice":"hi-IN-MadhurNeural","voice_changed":False,
                    "hindi_pronunciation_policy":"nasal-mark","hinglish_edge_policy":"madhur-mixed-v3",
                    "fallback_reason":None,"audio_sha256":d,"text_sha256":hashlib.sha256(script.encode()).hexdigest(),
                    "chunk_count":1,"strict_narration_qa":{"status":"TECHNICAL_PASS","repair_status":"PASS",
                    "speaker_status":"MATCH","mastering_status":"TECHNICAL_PASS","audio_sha256":d,
                    "reference_voice":"hi-IN-MadhurNeural","hinglish_edge_policy":"madhur-mixed-v3",
                    "hindi_pronunciation_policy":"nasal-mark",
                    "lexical_asr_engine":"local_qwen3_asr","lexical_asr_model":QWEN_ID}}
            for key, value in (("voice_changed",True),("actual_engine","chatterbox"),("voice","hi-IN-SwaraNeural"),
                               ("hinglish_edge_policy",None), ("hindi_pronunciation_policy","glide-nasal")):
                with self.assertRaises(ValueError):
                    verify_case(dict(report,**{key:value}),"hinglish",1,script,audio,60,[(0,60,script)])
            self.assertEqual(verify_case(report,"hinglish",1,script,audio,60,[(0,60,script)])["lexical"],"PASS")
            for key,val in (("lexical_asr_engine","local_faster_whisper"),("lexical_asr_model","wrong"),
                            ("reference_voice","hi-IN-SwaraNeural"),("hinglish_edge_policy",None)):
                original=report["strict_narration_qa"][key]
                report["strict_narration_qa"][key]=val
                with self.assertRaises(ValueError):
                    verify_case(report,"hinglish",1,script,audio,60,[(0,60,script)])
                report["strict_narration_qa"][key]=original

    def test_indic_missing_model_fails_before_any_synthesis(self):
        for language in ("hindi", "hinglish"):
            with self.subTest(language=language), tempfile.TemporaryDirectory() as temp:
                synth = Mock()
                modules = {
                    "huggingface_hub": SimpleNamespace(snapshot_download=Mock()),
                    "core.voice": SimpleNamespace(synthesise=synth),
                    "core.ffmpeg_utils": SimpleNamespace(probe_streams=Mock()),
                }
                with patch.dict(sys.modules, modules), patch.dict(os.environ), patch(
                        "tools.narration_duration_acceptance.provision_matrix_asr",
                        side_effect=RuntimeError("missing pinned model shard")) as provision:
                    root = Path(temp)/"case"
                    result = execute_case(language, 1, root)
                    provision.assert_called_once()
                    synth.assert_not_called()
                    self.assertEqual(result["status"], "FAIL")
                    self.assertIn("missing pinned model shard", result["error"])
                    self.assertEqual(json.loads((root/"case.json").read_text()), result)
                    self.assertEqual(json.loads((root/"evidence/case_diagnostic.json").read_text()), result)

    def test_hindi_long_case_requires_preflight_before_provider_use(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ), patch.dict(sys.modules, {
                "huggingface_hub": SimpleNamespace(snapshot_download=Mock()),
                "core.voice": SimpleNamespace(synthesise=Mock())}):
            with patch("tools.narration_duration_acceptance.provision_primary_asr") as provision:
                result = execute_case("hindi", 5, Path(temp)/"case")
                self.assertEqual(result["status"], "FAIL")
                self.assertIn("Successful same-run Hindi preflight", result["error"])
                provision.assert_not_called()

    def test_hindi_voice_and_complete_timing_text_are_enforced(self):
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp)/"voice.wav"
            audio.write_bytes(b"audio fixture")
            script = "प्रकाश चलता है।"
            identity = hashlib.sha256(audio.read_bytes()).hexdigest()
            voice = "hi-IN-SwaraNeural"
            selection = {"voice": voice, "policy": "hindi-fixed-qwen-nasal-v4",
                         "pronunciation_policy":"nasal-mark","asr_model":QWEN_ID,"recognition_language":"Hindi"}
            report = {"actual_engine": "edge", "requested_engine": "edge",
                      "language": "hindi", "fallback_reason": None, "audio_sha256": identity,
                      "text_sha256": hashlib.sha256(script.encode()).hexdigest(), "chunk_count": 1,
                      "voice": voice, "configured_voice": voice, "voice_changed": False,
                      "hindi_pronunciation_policy":"nasal-mark",
                      "strict_narration_qa": {"status": "TECHNICAL_PASS", "repair_status": "PASS",
                        "speaker_status": "MATCH", "mastering_status": "TECHNICAL_PASS",
                        "audio_sha256": identity, "reference_voice": voice,
                        "hindi_pronunciation_policy":"nasal-mark","lexical_asr_engine":"local_qwen3_asr","lexical_asr_model":QWEN_ID}}
            self.assertEqual(verify_case(report, "hindi", 1, script, audio, 60, [(0,60,script)],
                                        hindi_selection=selection)["lexical"], "PASS")
            with self.assertRaisesRegex(ValueError, "complete immutable script"):
                verify_case(report, "hindi", 1, script, audio, 60, [(0,60,"प्रकाश")],
                            hindi_selection=selection)
            report["voice"] = "hi-IN-MadhurNeural"
            with self.assertRaisesRegex(ValueError, "prequalified fixed voice"):
                verify_case(report, "hindi", 1, script, audio, 60, [(0,60,script)],
                            hindi_selection=selection)
            report["voice"]=voice
            report["hindi_pronunciation_policy"]="glide-nasal"
            with self.assertRaises(ValueError):
                verify_case(report,"hindi",1,script,audio,60,[(0,60,script)],hindi_selection=selection)
            report["hindi_pronunciation_policy"]="nasal-mark"
            legacy={"voice":voice,"beam_size":5,"policy":"hindi-contrast-sentence-v2"}
            with self.assertRaises(ValueError):
                verify_case(report,"hindi",1,script,audio,60,[(0,60,script)],hindi_selection=legacy)

    def test_matrix_uses_fixed_qwen_for_both_indic_languages(self):
        downloader=Mock(return_value="/fixture")
        qwen=Mock(return_value="/pinned")
        for language in ("hindi","hinglish"):
            for cache_only in ("0", "1"):
                with patch.dict(os.environ, {"STUDIO_QWEN_CACHE_ONLY": cache_only}):
                    self.assertEqual(provision_matrix_asr(language, Path("."), downloader, qwen=qwen), "/pinned")
                qwen.assert_called_with(offline=cache_only == "1")
            downloader.assert_not_called()
            self.assertEqual(primary_asr_id(language),QWEN_ID)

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
