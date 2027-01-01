import json
from contextlib import contextmanager
import unittest
from unittest.mock import patch

from core.content_qa import validate_shorts_script
from core import script_engine


def _script(lines):
    return {
        "title": "Why metals feel colder",
        "hook": "Same room, different feeling",
        "category": "science",
        "scenes": [
            {"say": line, "caption": line, "label": "Science",
             "image": "Close-up material comparison", "keywords": ["metal", "wood"]}
            for line in lines
        ],
    }


@contextmanager
def _offline_documentary_research():
    """Keep prompt-order tests independent of live catalogues and cached pages."""
    with (patch.object(script_engine, "research_topic", return_value=[]),
          patch("core.source_catalog.discover", return_value=[]),
          patch("core.documentary_discovery.independent_documentary_leads", return_value=[]),
          patch("core.documentary_research_engine.documentary_reference_leads", return_value=[]),
          patch("core.documentary_research_engine.load_cached_source_rows", return_value=[]),
          patch("core.documentary_research_engine.documentary_source_packet", return_value=[])):
        yield


class LongformHinglishQualityTests(unittest.TestCase):
    def test_documentary_retries_thin_evidence_before_repairing_language(self):
        thin = {
            "sources": [{"source_id": "S1", "title": "Reference", "publisher": "Publisher",
                         "url": "https://example.org/report"}],
            "claims": [{"claim_id": "C1", "text": "A claim", "source_ids": ["S1"], "evidence": "Page 4"}],
            "sections": [{"narration": "An English-only chapter."} for _ in range(7)],
        }
        with (_offline_documentary_research(),
              patch.object(script_engine, "_ask_gemini", return_value=json.dumps(thin)) as ask,
              patch.object(script_engine, "_try_longform_language_fallback") as language):
            with self.assertRaisesRegex(ValueError, "only 1 complete source records"):
                script_engine.generate_longform_script("GPS clocks", "physics", 16, 18, "hinglish")
        language.assert_not_called()
        self.assertIn("discovery leads", ask.call_args_list[0].args[0])
        self.assertIn("Previously attempted URLs", ask.call_args_list[1].args[0])
        drafts = ask.call_args_list[2:]
        self.assertEqual(len(drafts), 3)
        self.assertEqual([call.kwargs.get("model_offset", 0) for call in drafts], [0, 1, 2])
        self.assertIn("at least 8 complete source records", drafts[0].args[0])
        self.assertIn("at least 15 distinct, checkable claims", drafts[0].args[0])
        self.assertIn("only 1 structured claims; need at least 15", drafts[1].args[0])

    def test_structure_failure_names_observed_shape(self):
        # Runs 51433028978/51435078954/51439321685: the parsed draft lacked
        # six narrated sections. The raised error must name the observed
        # shape (alias keys, section count, empty-narration positions) so
        # the failure is diagnosable from the run annotation alone, and
        # the retry prompt must name the exact top-level "sections" key.
        stub = {
            "title": "T",
            "chapters": [{"narration": "Chapter text."} for _ in range(6)],
            "sections": [{"narration": "Chapter text."},
                         {"narration": ""},
                         {"narration": "Chapter text."}],
        }
        with (_offline_documentary_research(),
              patch.object(script_engine, "_ask_gemini", return_value=json.dumps(stub)) as ask):
            with self.assertRaisesRegex(
                    ValueError, r"alias:chapters.*sections=3.*empty_narration_at=1"):
                script_engine.generate_longform_script("GPS clocks", "physics", 5, 6, "english")
        prompts = [call.args[0] for call in ask.call_args_list]
        self.assertTrue(any('"sections" array must' in prompt for prompt in prompts))

    def test_english_only_documentary_is_rejected_when_hinglish_was_requested(self):
        script = {"sections": [
            {"title": "Origins", "narration": " ".join(
                ["The Titanic was a large passenger ship built in Belfast."] * 30)},
            {"title": "Voyage", "narration": " ".join(
                ["The ship departed Southampton and crossed the North Atlantic."] * 30)},
        ]}
        with self.assertRaisesRegex(ValueError, "does not match the requested hinglish style"):
            script_engine.validate_longform_language(script, "hinglish")

    def test_natural_hinglish_is_checked_in_each_chapter(self):
        mixed = " ".join(
            ["जब धातु गरम होती है, तो उसके कण तेज़ी से हिलते हैं। Particles move faster."] * 35
        )
        script = {"sections": [
            {"title": "Origins", "narration": mixed},
            {"title": "Mechanism", "narration": mixed},
        ]}
        report = script_engine.validate_longform_language(script, "hinglish")
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(script["language"], "hinglish")
        self.assertTrue(all(item["hindi_words"] > 0 and item["english_words"] > 0
                            for item in report["sections"]))

    def test_one_english_only_chapter_fails_even_when_other_chapters_are_hinglish(self):
        mixed = " ".join(
            ["जब धातु गरम होती है, तो उसके कण तेज़ी से हिलते हैं। Particles move faster."] * 35
        )
        english = " ".join(["The ship crossed the North Atlantic during its voyage."] * 35)
        script = {"sections": [
            {"title": "Origins", "narration": mixed},
            {"title": "Voyage", "narration": english},
        ]}
        with self.assertRaisesRegex(ValueError, "Chapter 2 is not genuinely mixed-language"):
            script_engine.validate_longform_language(script, "hinglish")

    def test_longform_language_failure_uses_configured_groq_repair(self):
        import json
        from core import llm

        mixed = " ".join(
            ["जब क्वांटम सिस्टम की ऊर्जा बदलती है, तो उसकी मापी जा सकने वाली अवस्था भी बदल जाती है। The measurable state of the system changes as well."] * 35
        )
        repaired = {"title": "Quantum systems", "sections": [
            {"title": "Origins", "narration": mixed},
            {"title": "Mechanism", "narration": mixed},
        ]}
        provider = {"name": "groq", "model": "llama-test", "base_url": "https://example.test", "api_key": "test"}
        original = [s["narration"] for s in repaired["sections"]]
        with (patch.object(llm, "configured_providers", return_value=[provider]),
              patch.object(llm, "complete",
                           side_effect=[json.dumps({"sections": [{"index": i, "narration": mixed}]},
                                                   ensure_ascii=False)
                                        for i in range(2)]) as complete):
            result, repair_prompt = script_engine._try_longform_language_fallback(
                "Original documentary prompt", "hinglish",
                ValueError("English-only chapter"), repaired
            )

        self.assertIsNotNone(result)
        self.assertEqual(result["language_quality"]["status"], "PASS")
        self.assertEqual([s["title"] for s in result["sections"]], ["Origins", "Mechanism"])
        self.assertEqual(result["generation"]["provider"], "groq")
        self.assertEqual(complete.call_args.args[0]["name"], "groq")
        # One chapter per request: a single weak reply can no longer sink the rest.
        self.assertEqual(complete.call_count, 2)
        for call, index, narration in zip(complete.call_args_list, (0, 1), original, strict=True):
            chapters = json.loads(call.args[1].split("Chapters to edit:\n", 1)[1])
            # The payload carries the same chapter twice: the zero-based JSON
            # index the reply must echo, and the 1-based number the prose uses.
            self.assertEqual(chapters, [{"index": index, "narration": narration,
                                         "chapter_number": index + 1}])
            self.assertIn(f"chapter {index + 1} is index {index}", call.args[1])
            self.assertIn("The \"index\" value MUST be copied exactly", call.args[1])
        self.assertIn("LANGUAGE REPAIR REQUIRED", repair_prompt)
        self.assertIn("every chapter", repair_prompt.lower())

    def test_weak_rewriting_gets_one_measured_feedback_retry_with_the_same_provider(self):
        import json
        from core import llm

        english = ("The Hubble Space Telescope needed careful engineering decisions "
                   "during design and launch and later on orbit. ") * 8
        good = ("जब हबल दर्पण खराब निकला, तो इंजीनियर सावधान हो गए। "
                "Engineers acted carefully. ") * 8
        draft = {"sections": [{"narration": english, "claim_refs": ["C1"]}]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        provider = {"name": "groq", "model": "test"}
        # Under-mixed, not English-only: a couple of Hindi tokens prove the
        # model attempted mixing but undershot the per-chapter rule (run28's
        # groq reply was "3 Hindi, 84 English").
        undermixed = english + " यह यह"
        weak = json.dumps({"sections": [{"index": 0, "narration": undermixed}]},
                          ensure_ascii=False)
        fixed = json.dumps({"sections": [{"index": 0, "narration": good}]},
                           ensure_ascii=False)
        with (patch.object(llm, "configured_providers", return_value=[provider]),
              patch.object(llm, "complete", side_effect=[weak, fixed]) as complete,
              patch.object(script_engine.gemini_policy, "record_usage")):
            result, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)

        self.assertIsNotNone(result)
        self.assertEqual(result["language_quality"]["status"], "PASS")
        # The weak first attempt is re-asked of the SAME provider with its own
        # measured counts instead of rotating blind (run28 diagnosis).
        self.assertEqual(complete.call_count, 2)
        self.assertTrue(all(call.args[0]["name"] == "groq" for call in complete.call_args_list))
        feedback_prompt = complete.call_args_list[1].args[1]
        self.assertIn("Your PREVIOUS attempt", feedback_prompt)
        self.assertIn("FAILED validation", feedback_prompt)
        self.assertIn("Devanagari Hindi words", feedback_prompt)
        self.assertGreater(complete.call_args_list[1].kwargs.get("temperature", 0), 0.35)

    def test_hinglish_repair_prompt_demands_balanced_mixing_in_every_paragraph(self):
        prompt = script_engine._longform_language_repair_prompt(
            "Original documentary prompt", "hinglish", ValueError("English-only output")
        )
        self.assertIn("EVERY chapter", prompt)
        self.assertIn("never a single Latin word", prompt)
        self.assertIn("spelled in Devanagari", prompt)
        self.assertIn("do not target the validator's bare minimum", prompt)

    def test_one_bad_chapter_is_repaired_without_sending_or_replacing_good_chapters(self):
        from core import llm

        good = "जब धातु गरम होती है, तो उसके कण तेज़ी से हिलते हैं। Particles move faster. " * 20
        bad = "This chapter explains the motion of particles in warm metal and how they move faster. " * 20
        draft = {"sections": [{"narration": good, "claim_refs": ["C1"]},
                              {"narration": bad, "claim_refs": ["C2"]},
                              {"narration": good, "claim_refs": ["C3"]}]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        self.assertEqual(caught.exception.chapter_indexes, (1,))
        provider = {"name": "groq", "model": "test"}
        replies = [json.dumps({"sections": [{"index": 1, "narration": good}]}, ensure_ascii=False),
                   json.dumps({"sections": [{"index": 0, "narration": good}]}),
                   json.dumps({"sections": [{"index": 1, "narration": "कुछ words बहुत कम।"}]})]
        with (patch.object(llm, "configured_providers", return_value=[provider]),
              patch.object(llm, "complete", side_effect=replies) as complete,
              patch.object(script_engine.gemini_policy, "record_usage")):
            result, _ = script_engine._try_longform_language_fallback("Prompt", "hinglish", caught.exception, draft)
            for _ in range(2):
                rejected, _ = script_engine._try_longform_language_fallback("Prompt", "hinglish", caught.exception, draft)
                self.assertIsNone(rejected)
        sent = complete.call_args_list[0].args[1].split("Chapters to edit:\n", 1)[1]
        self.assertEqual(json.loads(sent), [{"index": 1, "narration": bad, "chapter_number": 2}])
        self.assertEqual(result["sections"][0], draft["sections"][0])

        self.assertEqual(result["sections"][1], {"narration": good, "claim_refs": ["C2"]})
        self.assertEqual(result["sections"][2], draft["sections"][2])

    def test_two_bad_chapters_are_sent_separately(self):
        from core import llm

        good = "जब धातु गरम होती है, तो उसके कण तेज़ी से हिलते हैं। Particles move faster. " * 20
        bad = "This chapter explains the motion of particles in warm metal and how they move faster. " * 20
        draft = {"sections": [{"narration": text, "claim_refs": [f"C{i}"]}
                              for i, text in enumerate([good, bad, good, bad, good])]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft)
        self.assertEqual(caught.exception.chapter_indexes, (1, 3))
        replies = [json.dumps({"sections": [{"index": i, "narration": good}]}) for i in (1, 3)]
        with (patch.object(llm, "configured_providers", return_value=[{"name": "test"}]),
              patch.object(llm, "complete", side_effect=replies) as provider,
              patch.object(script_engine.gemini_policy, "record_usage")):
            result, _ = script_engine._try_longform_language_fallback("Prompt", "hinglish", caught.exception, draft)
        self.assertEqual(result["language_quality"]["status"], "PASS")
        for call, index in zip(provider.call_args_list, (1, 3), strict=True):
            chapters = json.loads(call.args[1].split("Chapters to edit:\n", 1)[1])
            self.assertEqual(chapters, [{"index": index, "narration": bad,
                                         "chapter_number": index + 1}])

    def test_first_pass_documentary_prompt_carries_the_hinglish_style_rules(self):
        """The generation prompt itself must demand code-mixing (scheduled
        build 49210677446 burned every repair attempt on English-dominant
        first-pass narration)."""
        thin = {
            "sources": [{"source_id": "S1", "title": "Reference", "publisher": "Publisher",
                         "url": "https://example.org/report"}],
            "claims": [{"claim_id": "C1", "text": "A claim", "source_ids": ["S1"], "evidence": "Page 4"}],
            "sections": [{"narration": "An English-only chapter."} for _ in range(7)],
        }
        with (_offline_documentary_research(),
              patch.object(script_engine, "_ask_gemini", return_value=json.dumps(thin)) as ask,
              patch.object(script_engine, "_try_longform_language_fallback")):
            with self.assertRaisesRegex(ValueError, "only 1 complete source records"):
                script_engine.generate_longform_script("GPS clocks", "physics", 16, 18, "hinglish")
        # call 0 is source discovery; the documentary prompt carries the guide.
        prompts = [call.args[0] for call in ask.call_args_list]
        style_prompts = [text for text in prompts if "NARRATION LANGUAGE STYLE" in text]
        self.assertTrue(style_prompts, "documentary prompt must carry the language style rules")
        prompt = style_prompts[0]
        self.assertIn("NARRATION LANGUAGE STYLE (Hinglish", prompt)
        self.assertIn("never a single Latin word", prompt)
        self.assertIn("within every paragraph", prompt)
        self.assertIn("never fall below 12%", prompt)
        # claim/evidence text must stay English for passage matching, in every language
        self.assertIn("write every claim's text", prompt)
        self.assertIn("stay in English so source verification", prompt)

    def test_english_first_pass_prompt_forbids_devanagari(self):
        guide = script_engine.LONGFORM_LANGUAGE_STYLE["english"]
        self.assertIn("Do not use Devanagari", guide)
        self.assertIn("conversational English", script_engine.LONGFORM_LANGUAGE_STYLE["english"])

    def test_hindi_first_pass_prompt_requires_devanagari(self):
        guide = script_engine.LONGFORM_LANGUAGE_STYLE["hindi"]
        self.assertIn("Devanagari", guide)
        self.assertIn("Do not write English-only narration", guide)

    def test_repair_rewrite_that_changes_numeric_evidence_is_rejected(self):
        """The numeric-evidence guard now protects whole-script repairs too,
        not only focused single-chapter repairs."""
        from core import llm

        english_a = "The merger closed in 2024 after regulators approved it. "
        english_b = "Investors lost money when the timetable slipped. "
        draft = {"sections": [
            {"narration": english_a * 6},
            {"narration": english_b * 6},
        ]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        self.assertEqual(caught.exception.chapter_indexes, ())  # global failure
        # Each chapter rewrite stays within the 0.8-1.25 length band of its
        # own original, so the ONLY reason chapter 1 is rejected is the year.
        bad0 = "जब नियामकों ने विलय को मंज़ूरी दी, तो वह 2025 में बंद हुआ। It officially closed. " * 4
        bad1 = "जब समय सारणी टली, तो नुकसान हुआ। Investors paid dearly. " * 5
        good0 = "जब नियामकों ने विलय को मंज़ूरी दी, तो वह 2024 में बंद हुआ। It officially closed. " * 4
        provider = {"name": "groq", "model": "test"}
        with (patch.object(llm, "configured_providers", return_value=[provider]),
              patch.object(llm, "complete",
                           side_effect=[json.dumps({"sections": [{"index": i, "narration": text}]})
                                        for i, text in ((0, bad0), (1, bad1))]),
              patch.object(script_engine.gemini_policy, "record_usage")):
            rejected, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)
        self.assertIsNone(rejected)
        # The same structure with numbers preserved passes per-chapter repair.
        with (patch.object(llm, "configured_providers", return_value=[provider]),
              patch.object(llm, "complete",
                           side_effect=[json.dumps({"sections": [{"index": i, "narration": text}]},
                                                   ensure_ascii=False)
                                        for i, text in ((0, good0), (1, bad1))]),
              patch.object(script_engine.gemini_policy, "record_usage")):
            repaired, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)
        self.assertIsNotNone(repaired)
        self.assertEqual(repaired["language_quality"]["status"], "PASS")
        self.assertIn("2024", repaired["sections"][0]["narration"])
        self.assertNotIn("2025", repaired["sections"][0]["narration"])

    def test_language_failure_message_names_every_provider_rejection(self):
        message = script_engine._language_failure_message(
            ValueError("Hinglish narration has only 10% Hindi"),
            ["groq: HTTP 401 unauthorized", "cerebras: response missing sections"])
        self.assertIn("after Gemini retries", message)
        self.assertIn("Provider rejections: groq: HTTP 401 unauthorized", message)
        self.assertIn("cerebras: response missing sections", message)

    def test_language_failure_message_says_when_no_provider_was_configured(self):
        message = script_engine._language_failure_message(ValueError("english only"), [])
        self.assertIn("No configured fallback provider was available", message)
        self.assertIn("check LLM provider API keys", message)

    def test_language_failure_message_leads_with_the_repair_channel(self):
        """run49868650397: the annotation channel truncated at600 chars and
        cut off the repair tail. The channel must lead so the root cause
        survives any truncation."""
        message = script_engine._language_failure_message(
            ValueError("Chapter 1 is not genuinely mixed-language. " * 20),
            ["chapter 1 via groq: quota exceeded"])
        self.assertLess(message.index("Provider rejections:"),
                        message.index("Validation:"))
        self.assertGreater(message.index("chapter 1 via groq"), 0)

    def test_language_repair_failures_are_recorded_for_the_failure_annotation(self):
        """The fallback must publish its redacted rejections both to the
        diagnostics file and to the module global the raise site prints."""
        from core import llm

        draft = {"sections": [{"narration": "English only chapter. " * 30}]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        with (patch.object(llm, "configured_providers", return_value=[{"name": "groq", "model": "t"}]),
              patch.object(llm, "complete", side_effect=llm.LLMError("groq", "quota exceeded"))):
            result, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)
        self.assertIsNone(result)
        # Chapter-aware rejection records: which chapter, via which provider.
        self.assertEqual(script_engine._LAST_LANGUAGE_REPAIR_FAILURES,
                         ["chapter 1 via groq: quota exceeded"])
        message = script_engine._language_failure_message(
            caught.exception, script_engine._LAST_LANGUAGE_REPAIR_FAILURES)
        self.assertIn("groq: quota exceeded", message)

    def test_network_timeout_in_repair_gets_one_bounded_retry(self):
        """Run49882001107: groq's chapter-2 rewrite was correctly rejected
        as English-only, then a single nvidia read timeout abandoned the
        whole build. A transient network class must get one bounded retry
        before the provider rotates."""
        from core import llm

        good = "जब धातु गरम होती है, तो उसके कण तेज़ी से हिलते हैं। Particles move faster. " * 11
        bad = "This chapter explains the motion of particles in warm metal. " * 15
        draft = {"sections": [{"narration": bad}]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        provider = {"name": "nvidia", "model": "test"}
        timeout_error = llm.LLMError(
            "nvidia", "Network failure calling nvidia: HTTPSConnectionPool(host="
            "'integrate.api.nvidia.com', port=443): Read timed out. (read timeout=180)")
        reply = json.dumps({"sections": [{"index": 0, "narration": good}]},
                           ensure_ascii=False)
        with (patch.object(llm, "configured_providers", return_value=[provider]),
              patch.object(llm, "complete",
                           side_effect=[timeout_error, reply]) as complete,
              patch.object(script_engine.time, "sleep") as sleep):
            result, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)
        self.assertIsNotNone(result)
        self.assertEqual(complete.call_count, 2)
        for call in complete.call_args_list:
            self.assertEqual(call.kwargs["attempts"], 1)
            self.assertLessEqual(call.kwargs["timeout"], 120)
        sleep.assert_called_once()
        self.assertLessEqual(sleep.call_args.args[0], 30.0)

    def test_value_error_rejection_is_not_retried_as_transient(self):
        """A validation rejection (English-only rewrite) must rotate to the
        next provider immediately — retrying a content failure is waste."""
        from core import llm

        bad = "This chapter explains the motion of particles in warm metal. " * 15
        draft = {"sections": [{"narration": bad}]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        provider = {"name": "groq", "model": "test"}
        english_rewrite = json.dumps({"sections": [{"index": 0, "narration": bad}]},
                                     ensure_ascii=False)
        with (patch.object(llm, "configured_providers", return_value=[provider]),
              patch.object(llm, "complete", return_value=english_rewrite) as complete,
              patch.object(script_engine.time, "sleep") as sleep):
            result, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)
        self.assertIsNone(result)
        self.assertEqual(complete.call_count, 1)
        sleep.assert_not_called()

    def test_rate_limited_provider_is_replaced_per_chapter_not_per_script(self):
        """One provider hitting its token limit must not sink chapters another
        provider can rewrite (scheduled failure 49739253126: org-level OTPM
        abandoned every remaining chapter and escalated the whole build)."""
        from core import llm

        good = ("जब दूरबीन का दर्पण साफ़ होता है, तो तस्वीरें फिर साफ़ हो जाती हैं। "
                "Scientists collect fresh data again. ") * 10
        bad = "This chapter explains the optics of the telescope mirror cleaning. " * 20
        draft = {"sections": [{"narration": text, "claim_refs": [f"C{i}"]}
                              for i, text in enumerate([good, bad, good])]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        self.assertEqual(caught.exception.chapter_indexes, (1,))

        limited = {"name": "groq", "model": "limited"}
        healthy = {"name": "other", "model": "healthy"}
        good_reply = json.dumps({"sections": [{"index": 1, "narration": good}]},
                                ensure_ascii=False)
        with (patch.object(llm, "configured_providers",
                           return_value=[limited, healthy]),
              patch.object(llm, "complete",
                           side_effect=[llm.LLMError("groq", "rate limit reached"),
                                        good_reply]) as complete,
              patch.object(script_engine.gemini_policy, "record_usage")):
            result, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)

        self.assertIsNotNone(result)
        # The failed chapter fell through to the healthy provider.
        self.assertEqual(complete.call_count, 2)
        self.assertEqual(complete.call_args_list[0].args[0]["name"], "groq")
        self.assertEqual(complete.call_args_list[1].args[0]["name"], "other")
        self.assertEqual(result["sections"][1]["narration"], good)
        self.assertEqual(result["sections"][0], draft["sections"][0])

    def test_rate_limit_wait_hint_retries_the_same_provider_once(self):
        """A429 that says 'try again in Xs' must wait and retry the same
        provider once before rotating — dispatch12 chapter5 died because the
        org-level token window freed up only ~15s later."""
        from core import llm

        good = ("जब दर्पण साफ़ होता है, तो तस्वीरें फिर से साफ़ हो जाती हैं। "
                "Scientists collect new data. ") * 10
        bad = "This chapter explains the mirror cleaning in orbit servicing. " * 20
        draft = {"sections": [{"narration": text, "claim_refs": [f"C{i}"]}
                              for i, text in enumerate([good, bad, good])]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        limited = {"name": "groq", "model": "qwen"}
        good_reply = json.dumps({"sections": [{"index": 1, "narration": good}]},
                                ensure_ascii=False)
        rate_limited = llm.LLMError(
            "groq", "Rate limit reached ... OTPM: Limit 1000 ... "
                    "Please try again in 2.5s.")
        with (patch.object(llm, "configured_providers", return_value=[limited]),
              patch.object(llm, "complete",
                           side_effect=[rate_limited, good_reply]) as complete,
              patch.object(script_engine.time, "sleep") as sleep,
              patch.object(script_engine.gemini_policy, "record_usage")):
            result, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)

        self.assertIsNotNone(result)
        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 2.5, places=1)
        # Same provider served the chapter on the retry — no rotation needed.
        self.assertEqual(complete.call_count, 2)
        self.assertEqual(complete.call_args_list[0].args[0]["name"], "groq")
        self.assertEqual(complete.call_args_list[1].args[0]["name"], "groq")
        self.assertEqual(result["sections"][1]["narration"], good)

    def test_chapter_mixing_helper_matches_the_gate_per_chapter_rule(self):
        """The repair-side helper must apply exactly the gate's per-chapter
        criterion (global 20-word floors never apply to a single chapter)."""
        good = ("जब नियामकों ने विलय को मंज़ूरी दी, तो वह 2024 में "
                "आधिकारिक रूप से बंद हुआ। The merger officially closed that year. ") * 4
        english_only = "The merger closed in 2024 after regulators approved it. " * 6
        # Passes as a chapter...
        self.assertIsNone(script_engine._hinglish_chapter_mixing_problem(good))
        self.assertIsNotNone(
            script_engine._hinglish_chapter_mixing_problem(english_only))
        # ...and the gate flags exactly the chapters the helper flags.
        weak = "कुछ हिंदी words यहाँ हैं। " * 3  # below the 8%/floor-5 rule
        draft = {"sections": [{"narration": good}, {"narration": weak},
                              {"narration": good}]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        self.assertEqual(caught.exception.chapter_indexes, (1,))
        self.assertIsNotNone(script_engine._hinglish_chapter_mixing_problem(weak))

    def test_weakly_mixed_repair_rotates_to_the_next_provider(self):
        """A rewrite that passes shape/numbers/length but leaves the chapter
        under-mixed must rotate, not escape as a raw error (dispatch13:
        chapter 6 at 19/260 Hindi/English)."""
        from core import llm

        # Length bands: bad=180 words -> rewrites must land in [144, 225].
        good = ("जब दूरबीन का दर्पण साफ़ होता है, तो तस्वीरें फिर साफ़ हो जाती हैं। "
                "Scientists collect fresh data again. ") * 9
        bad = "This chapter explains the optics of the mirror cleaning. " * 20
        # Length-OK but with a single Hindi token: fails the 8%/floor-5
        # per-chapter mixing rule.
        weak = ("This chapter explains the mirror optics and cleaning in "
                "orbit servicing. ") * 14 + " यह"
        draft = {"sections": [{"narration": text, "claim_refs": [f"C{i}"]}
                              for i, text in enumerate([good, bad, good])]}
        with self.assertRaises(script_engine.LongformLanguageError) as caught:
            script_engine.validate_longform_language(draft, "hinglish")
        weak_reply = json.dumps({"sections": [{"index": 1, "narration": weak}]},
                                ensure_ascii=False)
        good_reply = json.dumps({"sections": [{"index": 1, "narration": good}]},
                                ensure_ascii=False)
        with (patch.object(llm, "configured_providers",
                           return_value=[{"name": "first", "model": "a"},
                                        {"name": "second", "model": "b"}]),
              patch.object(llm, "complete",
                           side_effect=[weak_reply, weak_reply, good_reply]) as complete,
              patch.object(script_engine.gemini_policy, "record_usage")):
            result, _ = script_engine._try_longform_language_fallback(
                "Prompt", "hinglish", caught.exception, draft)

        self.assertIsNotNone(result)
        # An under-mixed rewrite gets ONE measured feedback retry with the same
        # provider; a second under-mixed reply still rotates to the next one.
        self.assertEqual(complete.call_count, 3)
        self.assertEqual(complete.call_args_list[0].args[0]["name"], "first")
        self.assertEqual(complete.call_args_list[1].args[0]["name"], "first")
        self.assertIn("Your PREVIOUS attempt", complete.call_args_list[1].args[1])
        self.assertEqual(complete.call_args_list[2].args[0]["name"], "second")
        self.assertEqual(result["sections"][1]["narration"], good)

    def test_english_and_hindi_language_modes_are_also_enforced(self):
        english = {"sections": [{"narration": "The ship crossed the North Atlantic."}]}
        self.assertEqual(script_engine.validate_longform_language(english, "english")["status"], "PASS")
        hindi = {"sections": [{"narration": " ".join(["जहाज समुद्र में आगे बढ़ रहा था।"] * 20)}]}
        self.assertEqual(script_engine.validate_longform_language(hindi, "hindi")["status"], "PASS")


class HinglishScriptQualityTests(unittest.TestCase):
    def test_english_only_script_fails_hinglish_qa(self):
        lines = [
            "Metal feels colder because it transfers heat away from your skin much faster than wood does.",
            "Both objects can share the same room temperature, but your hand senses heat flow.",
            "Thermal conductivity explains why the metal surface feels colder when you touch it.",
            "Wood slows heat transfer, so your skin loses energy more slowly than with metal.",
            "The temperature is equal, but the rate of heat transfer changes what you feel.",
        ]
        report = validate_shorts_script(_script(lines), "hinglish")
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("Hinglish" in issue for issue in report["issues"]))

    def test_every_hinglish_scene_must_mix_both_scripts(self):
        lines = [
            "जब धातु को छूते हैं, तो ऊष्मा जल्दी बाहर जाती है और हाथ को ठंडा लगता है। Heat leaves the surface quickly.",
            "दोनों का तापमान एक समान हो सकता है, लेकिन धातु ऊष्मा को तेज़ी से स्थानांतरित करती है। Both objects can share the same room temperature.",
            "इसीलिए आपकी त्वचा से ऊर्जा धातु में जल्दी जाती है और वह अधिक ठंडा लगता है। Your skin loses energy into the metal.",
            "लकड़ी ऊष्मा को धीरे स्थानांतरित करती है, इसलिए आपका हाथ उतना ठंडा महसूस नहीं करता। Wood slows heat transfer greatly.",
            "तो असली फ़र्क तापमान नहीं, बल्कि ऊष्मीय चालकता और ऊष्मा स्थानांतरण की गति है। Thermal conductivity explains the feeling.",
        ]
        report = validate_shorts_script(_script(lines), "hinglish")
        self.assertEqual(report["status"], "PASS", report["issues"])

    def test_scene_without_mixed_language_warns_even_if_other_scenes_are_hinglish(self):
        lines = [
            "जब धातु को छूते हैं, तो ऊष्मा जल्दी बाहर जाती है और हाथ को ठंडा लगता है। Heat leaves the surface quickly.",
            "दोनों का तापमान एक समान हो सकता है, लेकिन धातु ऊष्मा को तेज़ी से स्थानांतरित करती है। Both objects can share the same room temperature.",
            "इसीलिए आपकी त्वचा से ऊर्जा धातु में जल्दी जाती है और वह अधिक ठंडा लगता है। Your skin loses energy into the metal.",
            "लकड़ी ऊष्मा को धीरे स्थानांतरित करती है, इसलिए आपका हाथ उतना ठंडा महसूस नहीं करता। Wood slows heat transfer greatly.",
            "The temperature is equal, but the rate of heat transfer changes what you feel.",
        ]
        report = validate_shorts_script(_script(lines), "hinglish")
        self.assertNotEqual(report["status"], "FAIL", report["issues"])
        self.assertTrue(any("scene 5" in warning.lower() for warning in report["warnings"]),
                        report["warnings"])

    def test_isolated_latin_single_word_in_hinglish_scene_fails(self):
        lines = [
            "जब धातु को छूते हैं, तो ऊष्मा जल्दी बाहर जाती है। Heat leaves quickly.",
            "दोनों का तापमान एक समान हो सकता है, लेकिन metal ऊष्मा तेज़ी से ले जाती है। Both feel the same room temperature.",
            "इसीलिए आपकी त्वचा से ऊर्जा धातु में जल्दी जाती है। Your skin loses energy into the metal.",
            "लकड़ी ऊष्मा को धीरे स्थानांतरित करती है। Wood slows heat transfer greatly.",
            "तो असली फ़र्क तापमान नहीं, बल्कि ऊष्मीय चालकता है। Thermal conductivity explains the feeling.",
        ]
        report = validate_shorts_script(_script(lines), "hinglish")
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("single Latin-script word" in issue for issue in report["issues"]),
                        report["issues"])

    def test_devanagari_loanwords_with_english_sentences_pass(self):
        lines = [
            "जब धातु को छूते हैं, तो ऊष्मा जल्दी बाहर जाती है और हाथ को ठंडा लगता है। Heat leaves the surface quickly.",
            "दोनों का तापमान एक समान हो सकता है, लेकिन धातु ऊष्मा को तेज़ी से स्थानांतरित करती है। Both objects can share the same room temperature.",
            "इसीलिए आपकी त्वचा से ऊर्जा धातु में जल्दी जाती है और वह अधिक ठंडा लगता है। Your skin loses energy into the metal.",
            "लकड़ी ऊष्मा को धीरे स्थानांतरित करती है, इसलिए आपका हाथ उतना ठंडा महसूस नहीं करता। Wood slows heat transfer greatly.",
            "तो असली फ़र्क तापमान नहीं, बल्कि ऊष्मीय चालकता और ऊष्मा स्थानांतरण की गति है। Thermal conductivity explains the feeling.",
        ]
        report = validate_shorts_script(_script(lines), "hinglish")
        self.assertEqual(report["status"], "PASS", report["issues"])

    def test_digits_inside_hindi_sentences_fail_shorts_qa(self):
        lines = [
            "जब धातु को छूते हैं, तो ऊष्मा जल्दी बाहर जाती है। Heat leaves the surface quickly.",
            "दोनों का तापमान 25 डिग्री हो सकता है, लेकिन धातु ऊष्मा तेज़ी से ले जाती है। Both objects can share the same room temperature.",
            "इसीलिए आपकी त्वचा से ऊर्जा धातु में जल्दी जाती है। Your skin loses energy into the metal.",
            "लकड़ी ऊष्मा को धीरे स्थानांतरित करती है। Wood slows heat transfer greatly.",
            "तो असली फ़र्क तापमान नहीं, बल्कि ऊष्मीय चालकता है। Thermal conductivity explains the feel.",
        ]
        report = validate_shorts_script(_script(lines), "hinglish")
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("digits" in issue for issue in report["issues"]), report["issues"])
        hindi_lines = [
            "यह पानी दो सौ पचास डिग्री पर उबलता है और भाप बन जाता है।",
            "भाप के बुलबुले ऊपर उठते हैं और ठंडी हवा से टकराते हैं।",
            "इससे कप के भीतर दबाव बढ़ता है और ढक्कन हिलने लगता है।",
            "जब ढक्कन उठता है, तो भाप बाहर निकल जाती है।",
            "यही कारण है कि पानी उबलकर गिरता नहीं, भाप बनकर उड़ जाता है।",
        ]
        hindi_report = validate_shorts_script(_script(hindi_lines), "hindi")
        self.assertNotEqual(hindi_report["status"], "FAIL", hindi_report["issues"])

    def test_failed_hinglish_generation_uses_specific_corrective_prompt(self):
        english = _script([
            "Metal feels colder because it transfers heat away from your skin much faster than wood does.",
            "Both objects can share the same room temperature, but your hand senses heat flow.",
            "Thermal conductivity explains why the metal surface feels colder when you touch it.",
            "Wood slows heat transfer, so your skin loses energy more slowly than with metal.",
            "The temperature is equal, but the rate of heat transfer changes what you feel.",
        ])
        hinglish = _script([
            "जब धातु को छूते हैं, तो ऊष्मा जल्दी बाहर जाती है और हाथ को ठंडा लगता है। Heat leaves the surface quickly.",
            "दोनों का तापमान एक समान हो सकता है, लेकिन धातु ऊष्मा को तेज़ी से स्थानांतरित करती है। Both objects can share the same room temperature.",
            "इसीलिए आपकी त्वचा से ऊर्जा धातु में जल्दी जाती है और वह अधिक ठंडा लगता है। Your skin loses energy into the metal.",
            "लकड़ी ऊष्मा को धीरे स्थानांतरित करती है, इसलिए आपका हाथ उतना ठंडा महसूस नहीं करता। Wood slows heat transfer greatly.",
            "तो असली फ़र्क तापमान नहीं, बल्कि ऊष्मीय चालकता और ऊष्मा स्थानांतरण की गति है। Thermal conductivity explains the feeling.",
        ])
        with patch.dict("os.environ", {"SHORTS_SCRIPT_ATTEMPTS": "2"}), \
             patch.object(script_engine, "_ask_gemini",
                          side_effect=[json.dumps(english, ensure_ascii=False),
                                       json.dumps(hinglish, ensure_ascii=False)]) as ask, \
             patch.object(script_engine, "_stamp_generation"), \
             patch.object(script_engine, "apply_configured_channel_profile",
                          return_value=("Engineering Physics", "", "")):
            result = script_engine.generate_shorts_script(
                "Why do metals feel colder than wood?", category="science", language="hinglish"
            )
        self.assertEqual(result["content_qa"]["status"], "PASS")
        self.assertEqual(ask.call_count, 2)
        self.assertIn("at least two natural Hindi words in Devanagari", ask.call_args_list[1].args[0])
        self.assertIn("Captions must follow the configured subtitle language", ask.call_args_list[1].args[0])

    def test_failed_hindi_generation_uses_specific_corrective_prompt(self):
        # Run 51519042409: Hindi Shorts generation returned English narration
        # twice; the retry must carry a Hindi-specific Devanagari repair
        # block (parity with the hinglish corrective prompt above).
        english = _script([
            "Metal feels colder because it transfers heat away from your skin much faster than wood does.",
            "Both objects can share the same room temperature, but your hand senses heat flow.",
            "Thermal conductivity explains why the metal surface feels colder when you touch it.",
            "Wood slows heat transfer, so your skin loses energy more slowly than with metal.",
            "The temperature is equal, but the rate of heat transfer changes what you feel.",
        ])
        hindi = _script([
            "जब धातु को छूते हैं, तो ऊष्मा जल्दी बाहर जाती है और हाथ को ठंडा लगता है।",
            "दोनों का तापमान एक समान हो सकता है, लेकिन धातु ऊष्मा को तेज़ी से स्थानांतरित करती है।",
            "इसीलिए आपकी त्वचा से ऊर्जा धातु में जल्दी जाती है और वह अधिक ठंडा लगता है।",
            "लकड़ी ऊष्मा को धीरे स्थानांतरित करती है, इसलिए आपका हाथ उतना ठंडा महसूस नहीं करता।",
            "तो असली फ़र्क तापमान नहीं, बल्कि ऊष्मीय चालकता और ऊष्मा स्थानांतरण की गति है।",
        ])
        with patch.dict("os.environ", {"SHORTS_SCRIPT_ATTEMPTS": "2"}), \
             patch.object(script_engine, "_ask_gemini",
                          side_effect=[json.dumps(english, ensure_ascii=False),
                                       json.dumps(hindi, ensure_ascii=False)]) as ask, \
             patch.object(script_engine, "_stamp_generation"), \
             patch.object(script_engine, "apply_configured_channel_profile",
                          return_value=("Engineering Physics", "", "")):
            result = script_engine.generate_shorts_script(
                "Why do metals feel colder than wood?", category="science", language="hindi"
            )
        self.assertNotEqual(result["content_qa"]["status"], "FAIL")
        self.assertEqual(ask.call_count, 2)
        self.assertIn("not written in Devanagari. Rewrite every scene", ask.call_args_list[1].args[0])


if __name__ == "__main__":
    unittest.main()


    def test_off_by_one_repair_reply_names_the_right_chapter(self):
        # Run 52151873146: groq was told "repair chapter 3" and shown the
        # zero-based index 2; it echoed index 3, and the rejection printed
        # "chapter 2" (the 0-based index) — pointing the reader at the wrong
        # chapter. The message is 1-based now and shows both numbers.
        import json
        from core import llm

        mixed = " ".join(
            ["जब क्वांटम सिस्टम की ऊर्जा बदलती है, तो उसकी मापी जा सकने वाली अवस्था भी बदल जाती है। The measurable state of the system changes as well."] * 20
        )
        draft = {"title": "Quantum", "sections": [
            {"title": "One", "narration": mixed},
            {"title": "Two", "narration": mixed},
            {"title": "Three", "narration": " ".join(["An English-only chapter about atomic clocks."] * 20)},
        ]}
        provider = {"name": "groq", "model": "llama-test", "base_url": "https://example.test",
                    "api_key": "test"}
        with patch.object(llm, "configured_providers", return_value=[provider]), \
             patch.object(llm, "complete",
                          side_effect=[json.dumps({"sections": [{"index": 3, "narration": mixed}]},
                                                  ensure_ascii=False)]):
            with self.assertRaises(script_engine.LongformLanguageError) as caught:
                script_engine.validate_longform_language(draft, "hinglish")
            result, _ = script_engine._try_longform_language_fallback(
                "prompt", "hinglish", caught.exception, draft)
        self.assertIsNone(result)
        failures = script_engine._LAST_LANGUAGE_REPAIR_FAILURES
        self.assertTrue(failures, "no provider rejection evidence was recorded")
        message = script_engine._language_failure_message(caught.exception, failures)
        self.assertIn("chapter 3", message)
        self.assertIn("provider returned 3", message)
        self.assertNotIn("for chapter 2 ", message)

class ShortsTargetedLanguageRepairTests(unittest.TestCase):
    """Run 52350392506: a language failure must repair only the bad scenes.

    The build failed twice with "Hinglish narration must genuinely mix Hindi in
    Devanagari with English in Latin script" and was thrown away. Both attempts
    re-asked for the whole script, so nothing forced the model to fix the
    offending lines, and every attempt that DID contain valid narration was
    discarded with the rest.
    """

    ENGLISH_ONLY = _script([
        "Metal feels colder because it moves heat away from your skin much faster.",
        "Both objects share the same room temperature, but your hand senses heat flow.",
        "Thermal conductivity explains why the metal surface feels colder to touch.",
        "Wood slows heat transfer, so your skin loses energy more slowly than metal.",
        "The temperature is equal, but the rate of heat transfer changes what you feel.",
    ])
    HINGLISH = _script([
        "जब धातु को छूते हैं तो ऊष्मा जल्दी बाहर जाती है। Heat leaves the surface quickly.",
        "दोनों का तापमान एक समान होता है, फिर भी हाथ को ठंडा लगता है। Both objects share one room temperature.",
        "असली कारण है ऊष्मीय चालकता। Thermal conductivity explains the feeling.",
        "लकड़ी ऊष्मा को धीरे स्थानांतरित करती है। Wood slows the heat transfer greatly.",
        "तो फ़र्क तापमान नहीं, ऊष्मा की गति है। The rate of heat transfer changes what you feel.",
    ])

    def _generate(self, side_effect, **env):
        environment = {"SHORTS_SCRIPT_ATTEMPTS": "2", "SHORTS_SCENE_REPAIR_ATTEMPTS": "2"}
        environment.update(env)
        with patch.dict("os.environ", environment), \
             patch.object(script_engine, "_ask_gemini", side_effect=side_effect) as ask, \
             patch.object(script_engine, "_stamp_generation"), \
             patch.object(script_engine, "research_topic", return_value=[]), \
             patch.object(script_engine, "apply_configured_channel_profile",
                          return_value=("Engineering Physics", "", "")):
            result = script_engine.generate_shorts_script(
                "Why do metals feel colder than wood?", category="science", language="hinglish")
        return result, ask

    def test_targeted_repair_rescues_a_monolingual_draft(self):
        repair = {"scenes": [{"scene": index + 1, "say": line}
                             for index, line in enumerate(
                                 [scene["say"] for scene in self.HINGLISH["scenes"]])]}
        result, ask = self._generate([
            json.dumps(self.ENGLISH_ONLY, ensure_ascii=False),
            json.dumps(self.ENGLISH_ONLY, ensure_ascii=False),
            json.dumps(repair, ensure_ascii=False),
        ])
        self.assertEqual(ask.call_count, 3)
        self.assertEqual(result["content_qa"]["status"], "PASS")
        self.assertEqual([scene["say"] for scene in result["scenes"]],
                         [scene["say"] for scene in self.HINGLISH["scenes"]])
        # Nothing outside the narration was disturbed by the repair.
        self.assertEqual(result["title"], self.ENGLISH_ONLY["title"])
        self.assertEqual([scene["caption"] for scene in result["scenes"]],
                         [scene["caption"] for scene in self.ENGLISH_ONLY["scenes"]])
        self.assertIn("SCENES TO REWRITE", ask.call_args_list[2].args[0])
        self.assertIn("Hinglish", ask.call_args_list[2].args[0])
        # The repair does not go back to the model that just failed twice.
        self.assertEqual(ask.call_args_list[2].kwargs.get("model_offset"), 1)

    def test_repair_only_touches_the_scenes_it_was_given(self):
        # Two scenes drop a single Latin word into a Hindi sentence (a real gate
        # failure); the other three already pass. Only those two are re-sent,
        # and a repair answer that volunteers a valid scene is discarded.
        scripts = json.loads(json.dumps(self.HINGLISH, ensure_ascii=False))
        scripts["scenes"][0]["say"] = "यह धातु की surface बहुत ठंडी लगती है। It feels colder."
        scripts["scenes"][1]["say"] = "क्योंकि ऊष्मा metal में जल्दी चली जाती है। Heat leaves fast."
        repair = {"scenes": [
            {"scene": 1, "say": self.HINGLISH["scenes"][0]["say"]},
            {"scene": 2, "say": self.HINGLISH["scenes"][1]["say"]},
            {"scene": 4, "say": "Totally rewritten scene that must be ignored."},
        ]}
        result, ask = self._generate([
            json.dumps(scripts, ensure_ascii=False),
            json.dumps(scripts, ensure_ascii=False),
            json.dumps(repair, ensure_ascii=False),
        ])
        self.assertEqual(ask.call_count, 3)
        request = ask.call_args_list[2].args[0]
        self.assertNotIn("Totally rewritten", request)
        self.assertIn("SCENES TO REWRITE", request)
        self.assertIn('"scene": 1', request)
        self.assertIn('"scene": 2', request)
        self.assertNotIn('"scene": 3', request)
        self.assertEqual(result["scenes"][3]["say"], self.HINGLISH["scenes"][3]["say"])
        self.assertEqual(result["content_qa"]["status"], "PASS")

    def test_empty_repair_response_uses_remaining_retry_budget(self):
        repair = {"scenes": [{"scene": index + 1, "say": scene["say"]}
                             for index, scene in enumerate(self.HINGLISH["scenes"])]}
        result, ask = self._generate([
            json.dumps(self.ENGLISH_ONLY, ensure_ascii=False),
            json.dumps(self.ENGLISH_ONLY, ensure_ascii=False),
            json.dumps({"scenes": []}),
            json.dumps(repair, ensure_ascii=False),
        ])
        self.assertEqual(ask.call_count, 4)
        self.assertEqual(result["content_qa"]["status"], "PASS")
        self.assertEqual(ask.call_args_list[3].kwargs.get("model_offset"), 2)

    def test_best_draft_survives_later_monolingual_generation(self):
        draft = json.loads(json.dumps(self.HINGLISH, ensure_ascii=False))
        # A complete English scene is intentionally REVIEW, not FAIL. Use the
        # actual hard-gate defect (an isolated Latin loanword inside Hindi).
        draft["scenes"][0]["say"] = "यह धातु की surface बहुत ठंडी लगती है। It feels colder."
        self.assertEqual(validate_shorts_script(draft, "hinglish")["status"], "FAIL")
        repair = {"scenes": [{"scene": 1, "say": self.HINGLISH["scenes"][0]["say"]}]}
        result, ask = self._generate([
            json.dumps(draft, ensure_ascii=False),
            json.dumps(self.ENGLISH_ONLY, ensure_ascii=False),
            json.dumps(repair, ensure_ascii=False),
        ])
        self.assertEqual(result["content_qa"]["status"], "PASS")
        self.assertIn('"scene": 1', ask.call_args_list[2].args[0])
        self.assertNotIn('"scene": 2', ask.call_args_list[2].args[0])
        self.assertEqual(result["scenes"][1], draft["scenes"][1])

    def test_exhausted_repair_reports_the_invalid_scenes(self):
        with self.assertRaisesRegex(ValueError, "invalid scenes: 1, 2, 3, 4, 5"):
            self._generate([
                json.dumps(self.ENGLISH_ONLY, ensure_ascii=False),
                json.dumps(self.ENGLISH_ONLY, ensure_ascii=False),
                json.dumps({"scenes": []}, ensure_ascii=False),
            ])

    def test_repeated_attempts_rotate_the_provider_chain(self):
        # A deterministic provider keeps returning a deterministic answer; the
        # second attempt must move down the configured model/provider chain
        # instead of asking the same model the same question again.
        with patch.dict("os.environ", {"SHORTS_SCRIPT_ATTEMPTS": "2",
                                       "SHORTS_SCENE_REPAIR_ATTEMPTS": "0"}), \
             patch.object(script_engine, "_ask_gemini",
                          side_effect=[json.dumps(self.ENGLISH_ONLY, ensure_ascii=False),
                                       json.dumps(self.ENGLISH_ONLY, ensure_ascii=False)]) as ask, \
             patch.object(script_engine, "_stamp_generation"), \
             patch.object(script_engine, "research_topic", return_value=[]), \
             patch.object(script_engine, "apply_configured_channel_profile",
                          return_value=("Engineering Physics", "", "")):
            with self.assertRaisesRegex(ValueError, "invalid scenes: 1, 2, 3, 4, 5"):
                script_engine.generate_shorts_script(
                    "Why do metals feel colder than wood?", category="science",
                    language="hinglish")
        self.assertNotIn("model_offset", ask.call_args_list[0].kwargs)
        self.assertEqual(ask.call_args_list[1].kwargs.get("model_offset"), 1)


class NewsTargetedLanguageRepairTests(unittest.TestCase):
    def test_news_rechecks_grounding_after_targeted_language_repair(self):
        from core import news_auto
        story = {"headline": "A new science report",
                 "sources": [{"publisher": "Example", "title": "Report",
                              "url": "https://example.org/report"}]}
        draft = {"title": "Report", "scenes": [{"say": "English only."}]}
        repaired = {"title": "Report", "scenes": [{"say": "यह रिपोर्ट है। New findings."}]}
        for remaining_problems in ([], ["Script contains numbers not in the sources"]):
            with self.subTest(remaining_problems=remaining_problems), \
                 patch.dict("os.environ", {"NEWS_SCRIPT_ATTEMPTS": "2", "NEWS_TEMPLATE_FALLBACK": "false"}), \
                 patch.object(news_auto, "_evidence_text", return_value="Verified report"), \
                 patch.object(news_auto, "_build_news_description", return_value="Report"), \
                 patch.object(script_engine, "_ask_gemini", return_value=json.dumps(draft)) as ask, \
                 patch.object(script_engine, "_repair_shorts_scene_language", return_value=(dict(repaired), {})) as repair, \
                 patch("core.content_qa.shorts_language_diagnostics", return_value={"invalid_scenes": [0]}), \
                 patch.object(news_auto, "validate_news_script", side_effect=[
                     ["Hinglish language issue"], ["Hinglish language issue"], remaining_problems]) as validate:
                if remaining_problems:
                    with self.assertRaises(news_auto.NoPublishableStory):
                        news_auto.build_script(story, "hinglish")
                else:
                    result = news_auto.build_script(story, "hinglish")
                    self.assertEqual(result["language"], "hinglish")
                    self.assertEqual(result["scenes"], repaired["scenes"])
                self.assertEqual(ask.call_args_list[1].kwargs["model_offset"], 1)
                repair.assert_called_once()
                self.assertEqual(validate.call_count, 3)
                self.assertIs(validate.call_args.args[1], story)


class SpokenNumberCompoundTests(unittest.TestCase):
    """Run 52354412207: a hyphenated number must not cost the whole build."""

    def test_hyphenated_number_compound_is_expanded(self):
        from core.spoken_numbers import expand_number_compounds
        self.assertEqual(
            expand_number_compounds("Caesium-one-thirty-three atoms vibrate at a staggering rate."),
            "Caesium one thirty three atoms vibrate at a staggering rate.")
        self.assertEqual(expand_number_compounds("He is twenty-six years old."),
                         "He is twenty six years old.")
        self.assertEqual(expand_number_compounds("moving at seventeen-thousand miles per hour"),
                         "moving at seventeen thousand miles per hour")

    def test_ordinary_hyphenation_is_untouched(self):
        from core.spoken_numbers import expand_number_compounds
        for text in ("state-of-the-art lab", "three-dimensional map",
                     "STS-31 flew in 1990.", "Caesium one thirty three atoms."):
            with self.subTest(text=text):
                self.assertEqual(expand_number_compounds(text), text)
        self.assertTrue(expand_number_compounds("twenty-six") ==
                        expand_number_compounds(expand_number_compounds("twenty-six")))

    def test_generation_does_not_rewrite_authored_narration(self):
        # The prepared repair is deliberately NOT wired: rewriting authored
        # narration changes the ASR comparison target, and
        # tests/test_spoken_numbers.py::NotWiredTests requires live narration
        # verification before that is allowed. This test pins the decision so a
        # later change has to make it explicitly.
        from core import script_engine
        script = _script([
            "Caesium-one-thirty-three atoms vibrate at a staggering rate.",
            "Every tick of your watch is counted from that tiny quantum heartbeat.",
            "The atom is cooled and probed so nothing disturbs its rhythm.",
            "Microwave energy nudges the electrons and the response is measured.",
            "That count is what your clock silently trusts every single day.",
        ])
        with patch.object(script_engine, "_ask_gemini",
                          return_value=json.dumps(script, ensure_ascii=False)), \
             patch.object(script_engine, "_stamp_generation"), \
             patch.object(script_engine, "research_topic", return_value=[]), \
             patch.object(script_engine, "apply_configured_channel_profile",
                          return_value=("Engineering Physics", "", "")):
            result = script_engine.generate_shorts_script(
                "How a caesium atom defines one second", category="physics", language="english")
        self.assertEqual(result["scenes"][0]["say"],
                         "Caesium-one-thirty-three atoms vibrate at a staggering rate.")


class OverPreciseSpokenNumberTests(unittest.TestCase):
    """Run 52357415815: a thirteen-word cardinal must fail at script time."""

    LONG_HI = ("एक सेकंड तब होता है जब यह परमाणु नौ अरब इक्यानवे करोड़ बानवे लाख छह सौ "
               "इक्कीस हजार सात सौ सतहत्तर बार वाइब्रेट करता है।")

    def test_run52357415815_phrase_is_detected(self):
        from core.content_qa import over_precise_number_phrases
        found = over_precise_number_phrases(self.LONG_HI)
        self.assertEqual(len(found), 1)
        self.assertIn("सतहत्तर", found[0])

    def test_rounded_values_and_years_are_allowed(self):
        from core.content_qa import over_precise_number_phrases
        for text in ("यह परमाणु लगभग नौ अरब बार कंपन करता है।",
                     "It vibrates nine billion times a second.",
                     "It was decided in nineteen sixty seven by the same body.",
                     "It vibrates 9919821777 times a second."):
            with self.subTest(text=text):
                self.assertEqual(over_precise_number_phrases(text), [])

    def test_gate_fails_the_scene_with_an_actionable_message(self):
        from core.content_qa import validate_shorts_script
        script = _script([
            self.LONG_HI,
            "इसीलिए यह दुनिया का सबसे सटीक घड़ी मानक है। That is why it is the most exact clock.",
            "सीज़ियम परमाणु को ठंडा करके मापा जाता है। The atom is cooled before measurement.",
            "हर टिक इसी गिनती से बनता है। Every tick is counted from it.",
            "तो अगली बार घड़ी देखिए और इस परमाणु को याद कीजिए। Remember this atom next time.",
        ])
        report = validate_shorts_script(script, "hinglish")
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("word number" in issue for issue in report["issues"]), report["issues"])
        self.assertTrue(any("rounded value" in issue for issue in report["issues"]))

    def test_diagnostics_route_the_scene_to_the_targeted_repair(self):
        from core.content_qa import shorts_language_diagnostics
        script = _script([
            self.LONG_HI,
            "इसीलिए यह दुनिया का सबसे सटीक घड़ी मानक है। That is why it is the most exact clock.",
        ])
        diagnostics = shorts_language_diagnostics(script, "hinglish")
        self.assertEqual(diagnostics["invalid_scenes"], [0])
        self.assertIn("rounded value", diagnostics["reasons"][0])


class LongformStructureContractTests(unittest.TestCase):
    """Run 52452366198: five sections discarded a five-minute documentary.

    The structure gate requires one cold_open, one section per required type and
    an outro (six minimum). The prompt only ever said "retain the five-chapter
    investigative spine where relevant", so a model that merged or dropped a
    chapter produced a draft the gate rejected after three attempts with no
    indication of what the count had to be.
    """

    def test_prompt_states_the_gate_section_floor(self):
        from core import script_engine
        from core.documentary_editorial_engine import MINIMUM_SECTIONS, _REQUIRED
        prompt = script_engine.LONGFORM_PROMPT
        self.assertIn("{minimum_sections}", prompt)
        self.assertIn("{required_section_types}", prompt)
        self.assertEqual(script_engine._longform_minimum_sections(), MINIMUM_SECTIONS)
        self.assertEqual(set(script_engine._longform_required_section_types()), set(_REQUIRED))
        self.assertEqual(MINIMUM_SECTIONS, 6)

    def test_a_short_section_array_is_still_rejected(self):
        # The contract is stated in the prompt; the gate is unchanged, so a
        # draft that ignores it (5 sections) still fails closed.
        from core.documentary_editorial_engine import validate_documentary_script
        script = {"title": "T", "sources": [], "claims": [], "sections": [
            {"section_id": f"sec-{i}", "section_type": t, "title": "C",
             "narration": "Text.", "claim_refs": []}
            for i, t in enumerate(["cold_open", "context", "case_study",
                                   "mechanism", "outro"], start=1)]}
        with self.assertRaises(Exception) as caught:
            validate_documentary_script(script)
        self.assertIn("6", str(caught.exception))


class OrdinalDenominatorTests(unittest.TestCase):
    """Run 52510978759: "one eighty-six thousand four hundredth of a day".

    The QA grammar read the compound ordinal as the cardinal 186,004 while the
    recognizer heard "1 86,400th", so a correctly spoken line failed as a wrong
    number plus a dropped word and the build was discarded after every bounded
    re-synthesis. A denominator has to be said the way it is spoken.
    """

    def test_a_numeral_ordinal_is_rejected_at_script_time(self):
        from core.content_qa import unverifiable_ordinal_phrases
        self.assertEqual(len(unverifiable_ordinal_phrases(
            "For centuries, one second was merely one eighty-six thousand four hundredth of a day.")), 1)
        self.assertEqual(len(unverifiable_ordinal_phrases("It is one hundredth of a second faster.")), 1)

    def test_plain_speech_about_a_fraction_is_untouched(self):
        from core.content_qa import unverifiable_ordinal_phrases
        self.assertEqual(unverifiable_ordinal_phrases("It is a hundredth of a second faster."), [])
        self.assertEqual(unverifiable_ordinal_phrases(
            "The clock is stable to one part in eighty-six thousand four hundred."), [])
