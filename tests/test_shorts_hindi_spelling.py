"""Scheduled Shorts run 53286358894, including the safety warning."""
import unittest

from src.narration_phrase_qa import score


class HindiSpellingTests(unittest.TestCase):
    def test_attested_spellings_keep_raw_transcripts(self):
        for source, observed in (
            ("आख़िर यह पक्षी कैसे बच जाते हैं?", "आखिर यह पक्षी कैसे बच जाते हैं?"),
            ("बिजली बहने के लिए हमेशा दो चीज़ें चाहिए।", "बिजली बहने के लिए हमेशा दो चीजें चाहिए।"),
            ("इसलिए इलेक्ट्रॉन तार से ही गुज़र जाते हैं,", "इसलिए इलेक्ट्रॉन तार से ही गुजर जाते हैं।"),
            ("हाई वोल्टेज पर यह फिजिक्स कभी मत आज़माना।", "हाई वोल्टेज पर यह फिजिक्स कभी मत आजमाना।"),
        ):
            for language in ("hindi", "hinglish"):
                with self.subTest(source=source, language=language):
                    row = score(source, observed, language=language)
                    self.assertEqual(row["status"], "PASS")
                    self.assertEqual(row["expected_transcript"], source)
                    self.assertEqual(row["observed_transcript"], observed)

    def test_negation_numbers_and_distinct_words_still_block(self):
        for source, heard in (("कभी मत आज़माना", "कभी आजमाना"), ("दो चीज़ें", "तीन चीजें"),
                              ("राज़", "राज"), ("गुज़र", "गुज़रा"), ("आख़िर", "आखिरी")):
            with self.subTest(source=source):
                self.assertNotEqual(score(source, heard, language="hindi")["status"], "PASS")

    def test_news_retry_keeps_adjective_with_noun(self):
        from src.narration_production_gate import _hindi_clause_parts
        source = "विश्लेषण के अनुसार नई सुविधाओं की कमीशनिंग एक बड़ी चुनौती बनी हुई है।"
        parts = _hindi_clause_parts([source])
        self.assertEqual(parts[0], "विश्लेषण के अनुसार")
        self.assertTrue(parts[1].startswith("नई सुविधाओं"))
        self.assertEqual(" ".join(parts), source)
        for heard in (source.replace("नई", "नए"), source.replace("कमीशनिंग", "कमिश्निंग")):
            self.assertEqual(score(source, heard, language="hinglish")["status"], "REVIEW")
