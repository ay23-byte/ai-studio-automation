import json
from unittest import TestCase
from unittest.mock import patch

from core import news_auto, script_engine


class DraftRecovery(TestCase):
    def test_timeout_after_draft_keeps_good_scene_and_records_only_hashes(self):
        story = {"headline": "Science", "sources": [{"publisher": "Lab", "url": "https://example.org"}]}
        draft = {"title": "Science", "scenes": [{"say": "English only."}, {"say": "यह सही है। Good report."}]}
        reply = {"scenes": [{"scene": 1, "say": "यह रिपोर्ट है। New findings."},
                            {"scene": 2, "say": "Unrequested change"}]}
        history = []
        with patch.dict("os.environ", NEWS_SCRIPT_ATTEMPTS="2"), \
             patch.object(news_auto, "_evidence_text", return_value="Report"), \
             patch.object(news_auto, "_build_news_description", return_value="Report"), \
             patch.object(news_auto, "validate_news_script", side_effect=[["language"], []]) as validate, \
             patch("core.content_qa.shorts_language_diagnostics", side_effect=[
                 {"invalid_scenes": [0]}, {"invalid_scenes": [0], "reasons": ["language"]},
                 {"invalid_scenes": []}]), \
             patch("core.content_qa.validate_shorts_script", return_value={"status": "PASS"}), \
             patch.object(script_engine, "_ask_gemini", side_effect=[
                 json.dumps(draft), TimeoutError("private detail"), json.dumps(reply)]):
            result = news_auto.build_script(story, "hinglish", history=history)
        self.assertEqual(validate.call_count, 2)
        self.assertEqual(result["scenes"][1], draft["scenes"][1])
        self.assertEqual(result["scenes"][0]["say"], reply["scenes"][0]["say"])
        self.assertEqual(history[-1]["outcome"], "repaired")
        self.assertEqual(history[-1]["scenes"], [1])
        self.assertNotEqual(history[-1]["before_sha256"], history[-1]["after_sha256"])
        self.assertNotIn("English only", json.dumps(history))
        self.assertNotIn("private detail", json.dumps(history))

    def test_exhaustion_does_not_disclose_exception(self):
        story = {"headline": "Science", "sources": [{"publisher": "Lab"}]}
        with patch.object(news_auto, "_evidence_text", return_value="Report"), \
             patch.object(script_engine, "_ask_gemini", side_effect=TimeoutError("private detail")), \
             self.assertRaises(news_auto.NoPublishableStory) as caught:
            news_auto.build_script(story, "hindi")
        self.assertNotIn("private detail", str(caught.exception))

    def test_maximum_five_repairs_and_failure_evidence(self):
        import tempfile
        from pathlib import Path
        story = dict(headline="Science", reason="verified", region="world",
                     youtube_trend_score=0, sources=[{"publisher": "Lab"}])
        draft = {"title": "Science", "scenes": [{"say": "English only."}]}
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict("os.environ", NEWS_SCRIPT_ATTEMPTS="5", SHORTS_SCENE_REPAIR_ATTEMPTS="3"), \
             patch.object(news_auto, "select_story", return_value=(story, [])), \
             patch.object(news_auto, "_evidence_text", return_value="Report"), \
             patch.object(news_auto, "validate_news_script", return_value=["language"]), \
             patch("core.content_qa.shorts_language_diagnostics",
                   return_value={"invalid_scenes": [0], "reasons": ["language"]}), \
             patch("core.content_qa.validate_shorts_script", return_value={"status": "FAIL"}), \
             patch.object(script_engine, "_ask_gemini", return_value=json.dumps(draft)) as ask:
            with self.assertRaises(news_auto.NoPublishableStory):
                news_auto.run("hinglish", candidates=[], output_dir=Path(directory))
            self.assertEqual(ask.call_count, 6)
            reports = list(Path(directory).glob("script-attempt-*/repair_history.json"))
            self.assertEqual(len(reports), 1)
            events = json.loads(reports[0].read_text())
            self.assertEqual(len(events), 5)
            self.assertEqual(len({e["strategy"] for e in events}), 5)
            self.assertTrue(all(e["outcome"] == "failed" for e in events))

    def test_ambiguous_scene_identifiers_cannot_change_narration(self):
        draft = {"scenes": [{"say": "English only."}]}
        for indexes in ([True], [1.5], [1, 1]):
            reply = {"scenes": [{"scene": i, "say": "यह रिपोर्ट है। New findings."} for i in indexes]}
            def validate(script, language):
                return {"status": "FAIL" if script == draft else "PASS"}
            with self.subTest(indexes=indexes), \
                 patch.dict("os.environ", SHORTS_SCENE_REPAIR_ATTEMPTS="1"), \
                 patch("core.content_qa.shorts_language_diagnostics",
                       return_value={"invalid_scenes": [0], "reasons": ["language"]}), \
                 patch("core.content_qa.validate_shorts_script", side_effect=validate), \
                 patch.object(script_engine, "_ask_gemini", return_value=json.dumps(reply)):
                self.assertIsNone(script_engine._repair_shorts_scene_language(
                    draft, "hinglish", "Science", "news"))

    def test_english_template_is_audited(self):
        history = []
        story = {"headline": "Science", "sources": [{"publisher": "Lab", "url": "https://example.org"}]}
        with patch.dict("os.environ", NEWS_TEMPLATE_FALLBACK="1"), \
             patch.object(news_auto, "_evidence_text", return_value="Report"), \
             patch.object(news_auto, "_build_news_description", return_value="Report"), \
             patch.object(news_auto, "validate_news_script", return_value=[]), \
             patch.object(news_auto, "template_script", return_value={"title": "Report"}), \
             patch.object(script_engine, "_ask_gemini", side_effect=TimeoutError):
            news_auto.build_script(story, "english", history=history)
        self.assertEqual(history[-1]["strategy"], "grounded_english_template")
        self.assertEqual(history[-1]["outcome"], "repaired")
