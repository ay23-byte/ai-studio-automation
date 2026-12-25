import unittest
from src.code_video_sync_qa import compare, tokens


class SyncQATests(unittest.TestCase):
    def setUp(self):
        self.words = [{"start": .1, "end": .5, "text": "Energy"},
                      {"start": .6, "end": 1.0, "text": "ऊर्जा"}]
        self.ocr = [{"timestamp": .3, "text": "Energy"},
                    {"timestamp": .8, "text": "ऊर्जा"}]

    def test_multilingual_normalization(self):
        self.assertEqual(tokens("ENERGY, ऊर्जा।"), ["energy", "ऊर्जा"])
        result = compare(self.words, self.words, self.ocr, language="hinglish")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["word_error_rate"], 0)
        self.assertFalse(result["visual_highlight_onset_verified"])

    def test_wrong_word_and_missing_visual(self):
        wrong = [dict(self.words[0]), dict(self.words[1], text="तरंग")]
        report = compare(self.words, wrong, [], language="hinglish")
        self.assertEqual(report["status"], "REVIEW")
        self.assertEqual(report["word_error_rate"], .5)
        self.assertEqual(report["visual_word_presence_fraction"], 0)

    def test_temporal_shift(self):
        shifted = [dict(w, start=w["start"]+.4, end=w["end"]+.4) for w in self.words]
        report = compare(self.words, shifted, self.ocr, language="hinglish")
        self.assertEqual(report["status"], "REVIEW")
        self.assertAlmostEqual(report["max_word_boundary_error_seconds"], .4)

    def test_initial_alignment_target_50ms(self):
        # Engine C: the first aligned word boundary is the initial audio/video
        # alignment error; within 50 ms passes, beyond it fails the report.
        late_head = [dict(self.words[0], start=self.words[0]["start"]+.04,
                          end=self.words[0]["end"]+.04),
                     dict(self.words[1], start=self.words[1]["start"]+.04,
                          end=self.words[1]["end"]+.04)]
        report = compare(self.words, late_head, self.ocr, language="hinglish")
        self.assertEqual(report["status"], "PASS")
        self.assertAlmostEqual(report["initial_alignment_error_seconds"], .04)
        late_beyond = [dict(self.words[0], start=self.words[0]["start"]+.06,
                            end=self.words[0]["end"]+.06),
                       dict(self.words[1], start=self.words[1]["start"]+.06,
                            end=self.words[1]["end"]+.06)]
        report = compare(self.words, late_beyond, self.ocr, language="hinglish")
        self.assertEqual(report["status"], "REVIEW")
        self.assertAlmostEqual(report["initial_alignment_error_seconds"], .06)

    def test_p95_boundary_target_150ms(self):
        # 20 words, 3 shifted by 160 ms: the max stays under the 250 ms gate
        # but the p95 boundary error exceeds the 150 ms target -> REVIEW.
        base = [{"start": 1.0 + i * .6, "end": 1.3 + i * .6, "text": f"w{i}"}
                for i in range(20)]
        ocr = [{"timestamp": row["start"] + .1, "text": row["text"]} for row in base]
        shifted = [dict(row, start=row["start"] + (.16 if i in (2, 8, 14) else 0),
                        end=row["end"] + (.16 if i in (2, 8, 14) else 0))
                   for i, row in enumerate(base)]
        report = compare(base, shifted, ocr, language="english")
        self.assertAlmostEqual(report["max_word_boundary_error_seconds"], .16)
        self.assertGreater(report["p95_word_boundary_error_seconds"], .15)
        self.assertEqual(report["status"], "REVIEW")
        # Only 1 of 20 shifted (nearest-rank p95 of 20 values is the second
        # largest): p95 stays within the target while max does not.
        shifted2 = [dict(row, start=row["start"] + (.24 if i == 2 else 0),
                         end=row["end"] + (.24 if i == 2 else 0))
                    for i, row in enumerate(base)]
        report = compare(base, shifted2, ocr, language="english")
        self.assertLess(report["p95_word_boundary_error_seconds"], .15)
        self.assertGreater(report["max_word_boundary_error_seconds"], .2)
        # A single 240 ms outlier stays under the pre-existing 250 ms max
        # gate and meets the p95 target, so the report passes: the new gates
        # measure the distribution, they do not secretly tighten the max.
        self.assertEqual(report["status"], "PASS")

    def test_insertion_and_deletion(self):
        inserted = self.words + [{"start": 1.1, "end": 1.4, "text": "extra"}]
        self.assertEqual(compare(self.words, inserted, self.ocr, language="hinglish")["word_error_rate"], .5)
        self.assertEqual(compare(self.words, self.words[:1], self.ocr, language="hinglish")["word_error_rate"], .5)

    def test_empty_and_invalid_timing(self):
        with self.assertRaises(ValueError):
            compare(self.words, [], self.ocr, language="hindi")
        with self.assertRaises(ValueError):
            compare(self.words, [dict(self.words[0], start=float("nan"))], self.ocr, language="english")
