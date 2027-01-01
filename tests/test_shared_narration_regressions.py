import unittest

from src.narration_phrase_qa import score


class SharedNarrationRegression(unittest.TestCase):
    def check(self, expected, heard, language, verdict="PASS"):
        result = score(expected, heard, language=language)
        self.assertEqual(result["status"], verdict, result["edits"])
        self.assertEqual(result["expected_transcript"], expected)
        self.assertEqual(result["observed_transcript"], heard)

    def test_hubble(self):
        expected = "supernova twenty-twenty-three-O-N-O inside the galaxy E-S-O four hundred and eighty G eleven"
        heard = "supernova 2023 ONO inside the galaxy ESO 480 G11"
        self.check(expected, heard, "english")
        for a, b in [("ONO", "ON"), ("G11", "D11"), ("480", "481"), ("ESO", "SO")]:
            self.check(expected, heard.replace(a, b), "english", "REVIEW")

    def test_ordinal_values(self):
        for lang in ("english", "hinglish", "hindi"):
            self.check("two hundred fiftieth birthday", "250th birthday", lang)
            self.check("21st anniversary", "twenty-first anniversary", lang)
            for wrong in ("250", "251st", "250st", "25th"):
                self.check("two hundred fiftieth birthday", wrong + " birthday", lang, "REVIEW")

    def test_shorts(self):
        for lang in ("hindi", "hinglish"):
            self.check("मुफ़्त ताक़त नहीं मिलती।", "मुफ्त ताकत नहीं मिलती।", lang)
            self.check("पैर पेडल को दबाता है, जबकि ब्रेक पैड हिलते हैं।",
                       "पैर पैडल को दबाता है, जबकि ब्रेक पेड हिलते हैं।", lang)
            self.check("पैड", "पेड", lang, "REVIEW")
            self.check("ब्रेक पैड दो", "ब्रेक पेड तीन", lang, "REVIEW")
            self.check("आधिकारिक मंज़ूरी मिल गई है।", "आधिकारिक मंजूरी मिल गई है।", lang)
            self.check("कॉस्ट्यूम डिज़ाइन पर", "कॉस्ट्यूम डिजाइन पर", lang)
            self.check("मंज़ूरी नहीं मिली", "मंजूरी मिली", lang, "REVIEW")
