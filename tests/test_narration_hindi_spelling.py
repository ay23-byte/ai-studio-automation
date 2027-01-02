"""Spelling-only regressions from scheduled GS runs 52737600227 and 52956391743."""
import unittest

from src.narration_phrase_qa import score


class HindiLexicalEvidenceTests(unittest.TestCase):
    def test_attested_spelling_preserves_transcripts_and_records_the_fold(self) -> None:
        for language in ("hindi", "hinglish"):
            for authored, heard in [
                ("इसलिए यह नज़ारा सिर्फ़ बहुत नमी वाली हवा में ही दिखाई देता है।",
                 "इसलिए यह नजारा सिर्फ बहुत नमी वाली हवा में ही दिखाई देता है।"),
                ("कुदरत में कोई मुफ़्त ताक़त नहीं मिलती।", "कुदरत में कोई मुफ्त ताकत नहीं मिलती।"),
                ("इसीलिए सिर्फ़ एक उंगली के बराबर ताक़त से भी,", "इसीलिए सिर्फ एक उंगली के बराबर ताकत से भी"),
            ]:
                with self.subTest(language=language, authored=authored):
                    result = score(authored, heard, language=language)
                    self.assertEqual(result["status"], "PASS")
                    self.assertEqual(result["expected_transcript"], authored)
                    self.assertEqual(result["observed_transcript"], heard)
                    self.assertTrue(result["lexical_spelling_equivalences"])

    def test_real_substitutions_and_omissions_remain_review(self) -> None:
        for authored, heard in [
            ("पर यह कोन शेप में ही क्यों दिखता है?", "पर यह कौन शेप में ही क्यों दिखता है?"),
            ("मुफ़्त ताक़त नहीं मिलती", "मुफ्त ताकत मिलती"),
            ("ताक़त दस गुना", "ताकत बीस गुना"),
            ("नज़ारा", "नजर"), ("राज़", "राज"), ("पैड", "पेड"),
        ]:
            with self.subTest(authored=authored):
                self.assertEqual(score(authored, heard, language="hinglish")["status"], "REVIEW")
