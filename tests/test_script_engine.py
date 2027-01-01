import tempfile
import unittest
from unittest.mock import patch, Mock

from core import script_engine


class GeminiFailoverTests(unittest.TestCase):
    def test_primary_outage_uses_next_configured_model(self):
        outage = script_engine.GeminiRequestError(
            "primary", "HTTP 503 unavailable", status_code=503, retryable=True
        )
        with patch.object(script_engine, "GEMINI_API_KEY", "test-key"), \
             patch.object(script_engine, "GEMINI_MODEL", "primary"), \
             patch.object(script_engine, "GEMINI_FALLBACK_MODELS", ["fallback-a"]), \
             patch.object(script_engine.time, "sleep"), \
             patch.object(script_engine, "_ask_model", side_effect=[outage, '{"title":"valid response"}']) as call:
            result = script_engine._ask_gemini("prompt")
        self.assertEqual(result, '{"title":"valid response"}')
        self.assertEqual([c.args[1] for c in call.call_args_list], ["primary", "fallback-a"])

    def test_documentary_quality_retry_starts_with_the_next_configured_model(self):
        failure = script_engine.GeminiRequestError("alternate", "Unavailable", status_code=503, retryable=True)
        with (patch.object(script_engine, "GEMINI_MODEL", "primary"),
              patch.object(script_engine, "GEMINI_FALLBACK_MODELS", ["alternate", "third"]),
              patch.object(script_engine, "GEMINI_API_KEY", "test-key"),
              patch.object(script_engine, "_ask_model", side_effect=[failure, '{"title":"valid"}']) as ask):
            result = script_engine._ask_gemini("documentary rewrite", model_offset=1)
        self.assertEqual(result, '{"title":"valid"}')
        self.assertEqual([call.args[1] for call in ask.call_args_list], ["alternate", "third"])

    def test_non_retryable_auth_error_does_not_rotate_models(self):
        failure = script_engine.GeminiRequestError(
            "primary", "HTTP 403 forbidden", status_code=403, retryable=False
        )
        with patch.object(script_engine, "GEMINI_API_KEY", "test-key"), \
             patch.object(script_engine, "GEMINI_MODEL", "primary"), \
             patch.object(script_engine, "GEMINI_FALLBACK_MODELS", ["fallback"]), \
             patch.object(script_engine, "_ask_model", side_effect=failure) as call:
            with self.assertRaisesRegex(RuntimeError, "403"):
                script_engine._ask_gemini("prompt")
        call.assert_called_once()

    def test_missing_api_key_fails_before_network(self):
        with patch.object(script_engine, "GEMINI_API_KEY", ""):
            with self.assertRaisesRegex(RuntimeError, "GEMINI_API_KEY"):
                script_engine._ask_gemini("prompt")

    def test_malformed_gemini_json_fails_over_to_groq(self):
        groq = {"name": "groq", "model": "llama-test"}
        valid_json = '{"title":"Recovered","sections":[]}'
        with patch.object(script_engine, "GEMINI_API_KEY", "test-key"), \
             patch.object(script_engine, "_ask_gemini_models", return_value='{"title":"broken\\q"}'), \
             patch("core.llm.configured_providers", return_value=[groq]), \
             patch("core.llm.complete", return_value=valid_json) as complete, \
             patch.object(script_engine.gemini_policy, "record_usage"):
            result = script_engine._ask_gemini("prompt")
        self.assertEqual(script_engine._parse(result)["title"], "Recovered")
        complete.assert_called_once_with(groq, "prompt")

    def test_invalid_json_from_first_fallback_continues_to_next_provider(self):
        groq = {"name": "groq", "model": "llama-test"}
        cerebras = {"name": "cerebras", "model": "cerebras-test"}
        with patch.object(script_engine, "GEMINI_API_KEY", ""), \
             patch("core.llm.configured_providers", return_value=[groq, cerebras]), \
             patch("core.llm.complete", side_effect=['{"title":"broken\\q"}', '{"title":"valid"}']) as complete, \
             patch.object(script_engine.gemini_policy, "record_usage"):
            result = script_engine._ask_gemini("prompt")
        self.assertEqual(script_engine._parse(result)["title"], "valid")
        self.assertEqual([call.args[0]["name"] for call in complete.call_args_list], ["groq", "cerebras"])


    def test_longform_prompt_formats_without_json_key_error(self):
        prompt = script_engine.LONGFORM_PROMPT.format(
            topic="How Black Holes Bend Space and Time",
            category="science",
            duration_min=5,
            duration_max=7,
            language="Hindi",
            minimum_words=812,
            target_words=1050,
            target_wpm=150,
            maximum_words=1071,
            minimum_sections=script_engine._longform_minimum_sections(),
            required_section_types=", ".join(
                script_engine._longform_required_section_types()),
        )
        self.assertIn('"title"', prompt)
        self.assertIn('"sections"', prompt)
        self.assertIn("How Black Holes Bend Space and Time", prompt)
        self.assertIn("unmistakably spoken", prompt)
        self.assertIn("real, public, directly accessible source page", prompt)
        self.assertIn("Never invent an internal committee report", prompt)
        self.assertIn("Do not turn an observed outcome into an unverified technical cause", prompt)

    def test_parser_accepts_json_fence_and_trailing_commas(self):
        result = script_engine._parse('''```json
{"title":"Test","sections":[{"narration":"Hello","visuals":[],}],}
```''')
        self.assertEqual(result["title"], "Test")

    def test_parser_reports_malformed_or_truncated_json_clearly(self):
        with self.assertRaisesRegex(ValueError, "malformed or truncated JSON"):
            script_engine._parse('{"title":"unfinished"')

    def test_max_tokens_response_triggers_model_failover(self):
        response = Mock(status_code=200, text="", headers={})
        response.json.return_value = {
            "candidates": [{
                "finishReason": "MAX_TOKENS",
                "content": {"parts": [{"text": "{\\\"title\\\":"}]}
            }]
        }
        with patch.object(script_engine, "GEMINI_API_KEY", "test-key"), patch.object(script_engine.requests, "post", return_value=response), patch.object(script_engine.time, "sleep"):
            with self.assertRaisesRegex(script_engine.GeminiRequestError, "output-token limit"):
                script_engine._ask_model("prompt", "model", attempts=1)
    def test_http_503_retries_then_returns_success(self):
        first = Mock(status_code=503, text='temporarily unavailable', headers={})
        second = Mock(status_code=200, text='', headers={})
        second.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": '{"title":"ok"}'}]}}]
        }
        with patch.object(script_engine, "GEMINI_API_KEY", "test-key"), \
             patch.object(script_engine.requests, "post", side_effect=[first, second]) as post, \
             patch.object(script_engine.time, "sleep"), \
             patch.object(script_engine.random, "uniform", return_value=0):
            result = script_engine._ask_model("prompt", "model", attempts=2)
        self.assertEqual(result, '{"title":"ok"}')
        self.assertEqual(post.call_count, 2)


    def test_shorts_prompt_supports_english_hindi_and_hinglish(self):
        for language, expected in [
            ("English", "entire narration in Latin script only"),
            ("Hindi", "natural Hindi in Devanagari"),
            ("Hinglish", "natural spoken Hindi-English code-mixing. Hindi grammar and connectors in Devanagari"),
        ]:
            prompt = script_engine.SHORTS_PROMPT.format(
                topic="The science of black holes",
                category="science",
                channel_name="Engineering Physics",
                language=language,
                subtitle_language="english",
            )
            self.assertIn(expected, prompt)
            self.assertIn("Engineering Physics", prompt)
            self.assertIn("The science of black holes", prompt)
            self.assertIn("real human host", prompt)
            self.assertIn("brisk but comfortable pace", prompt)
            self.assertIn('"scenes"', prompt)
            self.assertIn('"caption" is concise subtitle text in english', prompt)

    def test_english_prompts_forbid_devanagari_explicitly(self):
        # Run 51374106639: English Shorts script failed content QA twice for
        # Devanagari narration. Both shared LANGUAGE paragraphs must state
        # the Latin-only rule unconditionally, not only the appended style.
        self.assertIn("never Devanagari, not even for names or technical terms",
                      script_engine.SHORTS_PROMPT)
        self.assertIn("never Devanagari, not even for names or technical terms",
                      script_engine.LONGFORM_PROMPT)

    def test_hinglish_prompt_requires_both_scripts_in_every_scene(self):
        prompt = script_engine.SHORTS_PROMPT.format(
            topic="Metals feel colder than wood",
            category="science",
            channel_name="Engineering Physics",
            language="Hinglish",
            subtitle_language="english",
        )
        self.assertIn("Every scene's spoken", prompt)
        self.assertIn("at least two natural Hindi words in Devanagari", prompt)
        self.assertIn("at least one complete English sentence or multi-word English phrase", prompt)
        self.assertIn("never drop a single Latin-script word", prompt)

    def test_shorts_generator_rejects_unknown_language(self):
        with self.assertRaisesRegex(ValueError, "english, hindi, hinglish"):
            script_engine.generate_shorts_script("Black holes", language="unknown")



class LongformStoryboardRepairTests(unittest.TestCase):
    def test_missing_visual_beats_are_repaired_without_inventing_evidence(self):
        script = {
            "sections": [{
                "title": "Outro",
                "narration": (
                    "The villages are not simply disappearing. Families are making "
                    "difficult choices as work, schools and services change. "
                    "The future depends on whether opportunity can return."
                ),
                "visuals": [],
            }]
        }
        repaired = script_engine._repair_longform_visual_anchors(script)
        validated = script_engine.validate_longform_storyboard(repaired)
        visuals = validated["sections"][0]["visuals"]
        self.assertEqual(len(visuals), 3)
        self.assertTrue(all(v["visual_type"] == "presenter" for v in visuals))
        narration = validated["sections"][0]["narration"].casefold()
        cursor = 0
        for beat in visuals:
            anchor = beat["narration_anchor"].casefold()
            position = narration.find(anchor, cursor)
            self.assertGreaterEqual(position, 0)
            cursor = position + len(anchor)
            self.assertEqual(beat["source_refs"], [])
            self.assertIn("unverified", beat["visual_prompt"].lower())

    def test_short_narration_cannot_be_fabricated_into_three_beats(self):
        script = {"sections": [{"narration": "Too short.", "visuals": []}]}
        with self.assertRaisesRegex(ValueError, "too little narration"):
            script_engine._repair_longform_visual_anchors(script)



class LongformVisualSchemaRepairTests(unittest.TestCase):
    def _script(self):
        narration = (
            "GPS satellites continuously broadcast precise timing signals. "
            "Receivers compare those signals to calculate distance. "
            "Einstein's relativity explains why satellite clocks need correction. "
            "Without those corrections, location errors would accumulate."
        )
        return {"sections": [{
            "title": "How GPS Works", "narration": narration,
            "visuals": [
                {"narration_anchor": "GPS satellites continuously broadcast", "visual_prompt": "GPS satellites in orbit", "keywords": ["GPS satellite"]},
                {"narration_anchor": "Receivers compare those signals", "visual_prompt": "GPS receiver calculating position", "keywords": ["GPS receiver"]},
                {"narration_anchor": "Einstein's relativity explains", "visual_prompt": "", "keywords": []},
                {"narration_anchor": "Without those corrections", "visual_prompt": "Satellite navigation map", "keywords": ["satellite navigation"]},
            ],
        }]}

    def test_missing_prompt_and_keywords_are_repaired_before_strict_validation(self):
        script = self._script()
        repaired = script_engine._normalize_longform_visual_fields(script, "How GPS Uses Einstein's Relativity")
        repaired = script_engine._repair_longform_visual_anchors(repaired)
        repaired = script_engine._normalize_longform_visual_fields(repaired, "How GPS Uses Einstein's Relativity")
        validated = script_engine.validate_longform_storyboard(repaired)
        beat = validated["sections"][0]["visuals"][2]
        self.assertTrue(beat["visual_prompt"])
        self.assertTrue(beat["keywords"])
        self.assertIn("relativity", beat["visual_prompt"].lower())

    def test_autofilled_prompt_tracks_anchor_after_chronology_repair(self):
        script = self._script()
        script["sections"][0]["visuals"][1]["narration_anchor"] = "Without those corrections"
        script["sections"][0]["visuals"][1]["visual_prompt"] = ""
        repaired = script_engine._normalize_longform_visual_fields(script, "GPS relativity")
        repaired = script_engine._repair_longform_visual_anchors(repaired)
        repaired = script_engine._normalize_longform_visual_fields(repaired, "GPS relativity")
        beat = repaired["sections"][0]["visuals"][1]
        self.assertIn(beat["narration_anchor"].lower(), beat["visual_prompt"].lower())
        self.assertIs(script_engine.validate_longform_storyboard(repaired), repaired)

    def test_missing_anchor_is_rebuilt_and_all_visuals_remain_chronological(self):
        script = self._script()
        script["sections"][0]["visuals"][1]["narration_anchor"] = ""
        repaired = script_engine._normalize_longform_visual_fields(script, "GPS relativity")
        repaired = script_engine._repair_longform_visual_anchors(repaired)
        repaired = script_engine._normalize_longform_visual_fields(repaired, "GPS relativity")
        self.assertIs(script_engine.validate_longform_storyboard(repaired), repaired)

    def test_non_object_visuals_and_short_storyboards_get_safe_narration_beats(self):
        script = self._script()
        script["sections"][0]["visuals"] = [None, "bad record"]
        repaired = script_engine._normalize_longform_visual_fields(script, "GPS relativity")
        repaired = script_engine._repair_longform_visual_anchors(repaired)
        repaired = script_engine._normalize_longform_visual_fields(repaired, "GPS relativity")
        visuals = script_engine.validate_longform_storyboard(repaired)["sections"][0]["visuals"]
        self.assertGreaterEqual(len(visuals), 3)
        self.assertTrue(all(v["visual_prompt"] and v["keywords"] for v in visuals))

    def test_safe_completion_never_swallows_a_validation_failure(self):
        with patch.object(script_engine, "complete_longform_storyboard",
                          side_effect=ValueError("unrepairable storyboard")):
            with self.assertRaisesRegex(ValueError, "completion failed after deterministic repair"):
                script_engine._complete_storyboard_safely({"sections": []}, "GPS relativity", "science")


class LongformNarrationExpansionTests(unittest.TestCase):
    def test_chapter_expansion_adds_narration_and_clears_runtime_floor(self):
        script = {
            "sections": [{
                "title": "Apollo context",
                "section_type": "context",
                "narration": "This is the existing narration with enough words to establish the section context.",
                "visuals": [],
            }]
        }
        addition = (
            "The important point is not simply that the engineering was difficult. "
            "The choices described above show how tightly connected the mission systems were. "
            "A decision in one area shaped the demands placed on the others, which is why "
            "the story is best understood as one coordinated technical effort rather than "
            "a collection of isolated achievements."
        )
        response = __import__("json").dumps({
            "section_additions": [{"section_index": 0, "additional_narration": addition}]
        })
        with patch.object(script_engine, "_ask_gemini", return_value=response), \
             patch.object(script_engine, "_repair_longform_visual_anchors", side_effect=lambda value: value), \
             patch.object(script_engine, "validate_longform_storyboard", side_effect=lambda value: value):
            expanded = script_engine._expand_longform_narration(
                script, "Apollo 11", "science", "English",
                target_words=45, minimum_words=35, max_passes=1,
            )
        self.assertGreaterEqual(script_engine.count_longform_narration_words(expanded), 35)
        self.assertIn("coordinated technical effort", expanded["sections"][0]["narration"])
        self.assertNotIn("coordinated technical effort", script["sections"][0]["narration"])

    def test_chapter_expansion_caps_oversized_model_additions(self):
        script = {
            "sections": [{
                "title": "Apollo context",
                "section_type": "context",
                "narration": " ".join(["original"] * 20),
                "visuals": [],
            }]
        }
        addition = " ".join(
            f"Sentence {index} explains the documented engineering context clearly."
            for index in range(80)
        )
        response = __import__("json").dumps({
            "section_additions": [{"section_index": 0, "additional_narration": addition}]
        })
        with patch.object(script_engine, "_ask_gemini", return_value=response), \
             patch.object(script_engine, "_repair_longform_visual_anchors", side_effect=lambda value: value), \
             patch.object(script_engine, "validate_longform_storyboard", side_effect=lambda value: value):
            expanded = script_engine._expand_longform_narration(
                script, "Apollo 11", "science", "English",
                target_words=100, minimum_words=90, max_passes=1,
            )
        count = script_engine.count_longform_narration_words(expanded)
        self.assertGreaterEqual(count, 90)
        self.assertLessEqual(count, 200)

    def test_chapter_expansion_still_fails_if_model_does_not_add_enough(self):
        script = {
            "sections": [{
                "title": "Context",
                "section_type": "context",
                "narration": "A short but valid original narration for this chapter.",
                "visuals": [],
            }]
        }
        response = __import__("json").dumps({
            "section_additions": [{
                "section_index": 0,
                "additional_narration": "This is a small supported addition that does not make the documentary long enough."
            }]
        })
        with patch.object(script_engine, "_ask_gemini", return_value=response), \
             patch.object(script_engine, "_repair_longform_visual_anchors", side_effect=lambda value: value), \
             patch.object(script_engine, "validate_longform_storyboard", side_effect=lambda value: value):
            with self.assertRaisesRegex(ValueError, "remains too short after chapter expansion"):
                script_engine._expand_longform_narration(
                    script, "Apollo 11", "science", "English",
                    target_words=100, minimum_words=90, max_passes=2,
                )


    def test_expansion_uses_four_bounded_passes_when_models_under_deliver(self):
        script = {
            "sections": [{
                "title": "Context",
                "section_type": "context",
                "narration": "The mission began with a difficult engineering question.",
                "visuals": [],
            }]
        }
        additions = [
            "The first supported explanation adds useful context about the engineering choices and shows why the original design problem mattered to the people responsible for the mission.",
            "A second pass explains how those choices shaped the demands on the wider system and why several technical constraints had to be considered together rather than treated as separate problems.",
            "The final pass connects the documented constraints to the consequences for the mission and clarifies what the available evidence can establish without adding unsupported dates or measurements."
        ]
        responses = [
            __import__("json").dumps({
                "section_additions": [{"section_index": 0, "additional_narration": addition}]
            })
            for addition in additions
        ]
        with (
            patch.object(script_engine, "_ask_gemini", side_effect=responses) as ask,
            patch.object(script_engine, "_repair_longform_visual_anchors", side_effect=lambda value: value),
            patch.object(script_engine, "validate_longform_storyboard", side_effect=lambda value: value),
        ):
            expanded = script_engine._expand_longform_narration(
                script, "Apollo 11", "science", "English",
                target_words=100, minimum_words=90,
            )
        self.assertGreaterEqual(script_engine.count_longform_narration_words(expanded), 90)
        self.assertEqual(ask.call_count, 3)
        self.assertNotIn("final pass", script["sections"][0]["narration"])

    def test_expansion_prompt_allocates_words_across_chapters(self):
        script = {
            "sections": [
                {"title": "Origins", "narration": " ".join(["origin"] * 40), "visuals": []},
                {"title": "Consequences", "narration": " ".join(["impact"] * 60), "visuals": []},
            ]
        }
        response = __import__("json").dumps({
            "section_additions": [{
                "section_index": 0,
                "additional_narration": "A supported explanation expands the historical context without adding unsupported claims.",
            }]
        })
        with (
            patch.object(script_engine, "_ask_gemini", return_value=response) as ask,
            patch.object(script_engine, "_repair_longform_visual_anchors", side_effect=lambda value: value),
            patch.object(script_engine, "validate_longform_storyboard", side_effect=lambda value: value),
        ):
            try:
                script_engine._expand_longform_narration(
                    script, "Apollo 11", "science", "English",
                    target_words=150, minimum_words=145, max_passes=1,
                )
            except ValueError:
                pass
        prompt = ask.call_args.args[0]
        self.assertIn('"target_additional_words"', prompt)
        self.assertIn('"Origins"', prompt)
        self.assertIn('"Consequences"', prompt)


    def test_longform_research_quality_gate_rejects_thin_dossier(self):
        script = {
            "sources": [
                {"source_id": "S1", "title": "One report", "publisher": "One",
                 "url": "https://one.example/report"}
            ],
            "claims": [
                {"claim_id": "C1", "text": "A factual claim", "source_ids": ["S1"],
                 "evidence": "Page 2"}
            ],
        }
        with self.assertRaisesRegex(ValueError, "only 1 complete source records"):
            script_engine.validate_longform_research_quality(script)

    def test_thin_dossier_error_includes_discovery_statistics(self):
        """The failure annotation must show where research starved (no leads,
        failed fetches, or a thin packet) — logs/artifacts are unreachable
        from some environments (49720260104 diagnosis)."""
        script = {
            "sources": [{"source_id": "S1", "title": "One", "publisher": "P",
                         "url": "https://p.example/r"}],
            "claims": [{"claim_id": "C1", "text": "Fact", "source_ids": ["S1"],
                        "evidence": "p2"}],
            "_discovery_stats": {"domains": 2, "gdelt": 0, "leads": 4,
                                 "pages": 2, "rounds": 3},
        }
        with self.assertRaisesRegex(
                ValueError,
                r"\[discovery: domains=2, gdelt=0, leads=4, pages=2, rounds=3\]"):
            script_engine.validate_longform_research_quality(script)

    def test_longform_research_quality_gate_accepts_complete_traceable_dossier(self):
        sources = [
            {"source_id": f"S{i}", "title": f"Report {i}", "publisher": f"Publisher {i}",
             "url": f"https://publisher{i}.example/report"}
            for i in range(1, 9)
        ]
        claims = [
            {"claim_id": f"C{i}", "text": f"Checkable claim {i}", "source_ids": [f"S{(i % 8) + 1}"],
             "evidence": f"Report section {i}"}
            for i in range(1, 16)
        ]
        script = {"sources": sources, "claims": claims}
        result = script_engine.validate_longform_research_quality(script)
        self.assertEqual(result["research_quality"]["source_count"], 8)
        self.assertEqual(result["research_quality"]["publisher_domain_count"], 8)
        self.assertEqual(result["research_quality"]["claim_count"], 15)
        self.assertEqual(result["research_quality"]["claim_coverage"], 1.0)
        self.assertTrue(result["research_quality"]["human_verification_required"])

    def test_focused_repair_rejects_unreviewed_additions_without_rewriting_the_draft(self):
        import json

        sources = [{"source_id": f"S{i}", "title": f"Report {i}", "publisher": f"Publisher {i}",
                    "url": f"https://publisher{i}.example/report"} for i in range(8)]
        claims = [{"claim_id": f"C{i}", "text": f"Original documented fact {i}", "source_ids": ["S0"],
                   "evidence": f"Report section {i}"} for i in range(9)]
        sections = [{"narration": f"The documentary reports observation number {i} in this chapter.",
                     "claim_refs": [f"C{i}"], "visuals": [{"source_refs": ["S0"]}]} for i in range(6)]
        draft = {"sections": sections, "sources": sources, "claims": claims}
        additions = [{"claim_id": f"C{i + 9}", "section_index": i,
                      "narration_anchor": f"observation number {i} in this chapter",
                      "text": f"New ledger entry for observation {i}", "claim_type": "fact",
                      "source_ids": [f"S{i}"], "evidence": f"Recorded measurement {i}"} for i in range(6)]
        from core.claim_repair import apply_response
        before = json.dumps(draft, sort_keys=True)
        for key in ("additions", "new_claims"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "human review"):
                apply_response(draft, {key: additions}, {}, deficit=6)
            self.assertEqual(json.dumps(draft, sort_keys=True), before)


if __name__ == "__main__":
    unittest.main()


class ShortsPackageCompletenessTests(unittest.TestCase):
    """The Shorts script contract must carry the §23 package fields (run 51770558362 audit)."""

    def test_shorts_prompt_contract_requests_description_and_sources(self):
        self.assertIn('"description"', script_engine.SHORTS_PROMPT)
        self.assertIn('"sources"', script_engine.SHORTS_PROMPT)
        self.assertIn("Natural 2-3 sentence SEO description", script_engine.SHORTS_PROMPT)

    def test_shorts_research_lookup_is_wired_and_non_fatal(self):
        import json as _json
        captured = {}

        def fake_research(topic, **kwargs):
            captured["topic"] = topic
            return [{"title": "Japan GDP", "url": "https://example.com/j",
                     "source": "example", "publisher": "Example", "date": "2026-12-25"}]

        def fake_ask(request, **kwargs):
            # The generator rotates the provider chain on each retry, so the
            # double accepts the model_offset keyword it may be called with.
            captured["request"] = request
            raise ValueError("stop before network QA path")

        with tempfile.TemporaryDirectory():
            with patch.object(script_engine, "research_topic", side_effect=fake_research), \
                 patch.object(script_engine, "_ask_gemini", side_effect=fake_ask):
                with self.assertRaises(ValueError):
                    script_engine.generate_shorts_script(
                        "How Japan transformed itself into a global industrial powerhouse",
                        category="history", language="hindi")
        self.assertEqual(captured["topic"],
                         "How Japan transformed itself into a global industrial powerhouse")
        self.assertIn("SOURCES RULE", captured["request"])
        self.assertIn("sources array from the research context", captured["request"])
        self.assertIn("Japan GDP", captured["request"])

    def test_shorts_research_failure_is_non_fatal(self):
        def boom(topic, **kwargs):
            raise OSError("offline")
        with patch.object(script_engine, "research_topic", side_effect=boom), \
             patch.object(script_engine, "_ask_gemini",
                          side_effect=ValueError("stop before network QA path")):
            # Must reach the script request (not die on the research lookup).
            with self.assertRaises(ValueError) as ctx:
                script_engine.generate_shorts_script("Test topic", category="science", language="english")
            self.assertNotIn("offline", str(ctx.exception))
