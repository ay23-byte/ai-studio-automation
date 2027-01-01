"""Independent source checks across languages, domains and units."""
import unittest
from core.news_auto import quantity_evidence, validate_news_script


class NewsGroundingTests(unittest.TestCase):
    def test_units_and_signs_cannot_be_changed_by_translation(self) -> None:
        for source, caption, matches in [
            ("12 kilometers", "१२ किलोमीटर", True),
            ("12 kilograms", "१२ किलोग्राम", True),
            ("12 kg", "१२ किलोमीटर", False),
            ("12 metres", "12 millimetres", False),
            ("30 km/h", "30 km", False),
            ("30 km/h", "३० किलोमीटर प्रति घंटा", True),
            ("12 percent", "−12%", False),
            ("-12 percent", "−१२ प्रतिशत", True),
        ]:
            with self.subTest(source=source, caption=caption):
                evidence = quantity_evidence({"title": caption}, {"sources": [{"title": source}]})
                self.assertEqual(len(evidence), 1)
                self.assertEqual(evidence[0]["source_indices"], [1] if matches else [])

    def test_attribution_requires_a_phrase_not_an_embedded_substring(self) -> None:
        for narration, valid in [("The launch was perfect.", False),
                                 ("The delay was misreported.", False),
                                 ("According to the agency, the launch went ahead.", True),
                                 ("रिपोर्ट के मुताबिक़ आज बारिश हुई।", True),
                                 ("सूत्रों के अनुसार आज बारिश हुई।", True)]:
            with self.subTest(line=narration):
                problems = validate_news_script({"scenes": [{"say": narration}]},
                                                {"sources": [{"title": "launch"}]})
                self.assertEqual(any("never attributes" in item for item in problems), not valid)
