"""Run 52409056749 and the whole scheduled Hinglish news history.

Every scheduled Hinglish news build from at least 51761000000 onward reported
"Daily news Short skipped: No grounded news script could be written (Hinglish
scene 1 drops a single Latin-script word into a Hindi sentence; ... scene 2 ...
scene 3 ... scene 4 ...)". The workflow concluded *success* while producing no
video, so the failure never appeared as a red run.

Two defects are pinned here:

1. core/news_auto.py and core/news_shorts_writer.py instructed the model to
   write "familiar English ... terms, names and official terms in Latin script"
   — exactly the shape the narration gate rejects. The instruction contradicted
   the validator, so a compliant model still failed the gate.
2. When the draft did fail, only the whole bulletin was regenerated. Nothing
   ever told the model which scene or which word to fix.
"""
import json
import unittest
from unittest.mock import patch

from core import news_auto
from core.content_qa import shorts_language_diagnostics, validate_shorts_script

STORY = {
    "title": "RBI keeps the repo rate unchanged",
    "headline": "RBI keeps the repo rate unchanged",
    "sources": [{"publisher": "The Hindu", "title": "RBI holds rates",
                 "url": "https://example.org/rbi", "text_snippet": "The central bank held the rate."}],
}


def _scenes(lines):
    return {"title": "RBI ने दरें नहीं बदलीं", "hook": "RBI ने दरें नहीं बदलीं",
            "category": "news",
            "scenes": [{"say": line, "caption": "कैप्शन", "label": "समाचार",
                        "image": "A central bank building", "keywords": ["bank"]}
                       for line in lines]}


BAD = _scenes([
    "भारतीय रिज़र्व बैंक ने आज रेपो रेट में कोई बदलाव नहीं किया। According to the report the rate stays.",
    "यह निर्णय महंगाई और विकास दर को देखते हुए लिया गया। The decision follows the inflation data.",
    "अगली समीक्षा में नए आंकड़ों पर विचार किया जाएगा। The next review looks at fresh data again.",
    "अर्थशास्त्रियों ने इस कदम को संतुलित बताया। Economists called the move balanced today.",
])
BAD["scenes"][2]["say"] = "अगली समीक्षा में नए UPI आंकड़ों पर विचार किया जाएगा। The next review looks at fresh data again."


def _repaired_script():
    script = json.loads(json.dumps(BAD, ensure_ascii=False))
    script["scenes"][2]["say"] = ("अगली समीक्षा में नए यूपीआई आंकड़ों पर विचार किया जाएगा। "
                                  "The next review looks at fresh data again.")
    return script


class NewsInstructionTests(unittest.TestCase):
    def test_auto_rule_does_not_ask_for_lone_latin_terms(self):
        rule = news_auto._LANGUAGE_RULES["hinglish"]
        self.assertNotIn("official terms in Latin script", rule)
        self.assertIn("spelled in Devanagari", rule)
        self.assertIn("two or more words", rule)
        # The rule must be compatible with the gate it is validated by: a line
        # written exactly as instructed has to pass.
        script = _scenes([
            "सरकार ने नया नियम लागू किया है। The new rule applies from next month.",
            "यह बदलाव सभी उपभोक्ताओं पर लागू होगा। Every consumer will see the change.",
            "कंपनियों को नई प्रक्रिया अपनानी होगी। Companies must adopt the new process.",
            "अधिकारियों ने स्पष्टीकरण भी जारी किया। Officials issued a clarification today.",
        ])
        report = validate_shorts_script(script, "hinglish")
        self.assertEqual(report["status"], "PASS", report["issues"])

    def test_reviewed_packet_writer_rule_matches_the_gate(self):
        from core import news_shorts_writer
        source = news_shorts_writer.__doc__ and open(
            "core/news_shorts_writer.py", encoding="utf-8").read()
        self.assertNotIn("technical terms and names in Latin script", source)
        self.assertIn("never as a lone Latin word", source)


class NewsTargetedRepairTests(unittest.TestCase):
    def test_failing_scene_is_repaired_without_regenerating_the_bulletin(self):
        repair = {"scenes": [{"scene": 3,
                              "say": _repaired_script()["scenes"][2]["say"]}]}
        with patch.object(news_auto, "_evidence_text", return_value="evidence"), \
             patch("core.script_engine._ask_gemini",
                   side_effect=[json.dumps(BAD, ensure_ascii=False),
                                json.dumps(BAD, ensure_ascii=False),
                                json.dumps(repair, ensure_ascii=False)]) as ask:
            script = news_auto.build_script(STORY, "hinglish")
        self.assertIn("यूपीआई", script["scenes"][2]["say"])
        self.assertEqual(ask.call_count, 3)
        # Only the failing scene was sent for repair.
        self.assertIn('"scene": 3', ask.call_args_list[2].args[0])
        self.assertNotIn('"scene": 1', ask.call_args_list[2].args[0])

    def test_a_repair_that_still_fails_the_news_gate_is_not_accepted(self):
        # Grounding rules stay fail-closed: repairing the language must not
        # smuggle past attribution, word-count or sourcing checks.
        #
        # The replaced scene carries a quantity the sources do not contain, so
        # the merged script fails the real gate twice: digits inside a Hindi
        # sentence, and "numbers or units that are not in the sources: 4200".
        # (A bare language repair would otherwise be accepted — the language
        # gate is the only thing wrong with the unrepaired draft.)
        repair = {"scenes": [{"scene": 3, "say": "अगली समीक्षा में 4,200 नए यूपीआई आंकड़ों पर विचार होगा।"}]}
        with patch.object(news_auto, "_evidence_text", return_value="evidence"), \
             patch.dict("os.environ", {"NEWS_TEMPLATE_FALLBACK": "0"}), \
             patch("core.script_engine._ask_gemini",
                   side_effect=[json.dumps(BAD, ensure_ascii=False),
                                json.dumps(BAD, ensure_ascii=False),
                                json.dumps(repair, ensure_ascii=False)]):
            with self.assertRaises(news_auto.NoPublishableStory):
                news_auto.build_script(STORY, "hinglish")


class DiagnosticNamingTests(unittest.TestCase):
    def test_diagnosis_names_the_offending_latin_word(self):
        script = _scenes(["सरकार ने नया OTP नियम लागू किया है। The rule applies soon."])
        reasons = shorts_language_diagnostics(script, "hinglish")["reasons"]
        self.assertIn("'OTP'", reasons[0])
        self.assertIn("Devanagari", reasons[0])
        issues = validate_shorts_script(script, "hinglish")["issues"]
        self.assertTrue(any("'OTP'" in issue for issue in issues), issues)


if __name__ == "__main__":
    unittest.main()
