import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.narration_speaker_qa import assess, cosine, digest, inspect_audio


class SpeakerQATests(unittest.TestCase):
    def test_cosine_validation(self):
        self.assertAlmostEqual(cosine([1, 2], [2, 4]), 1)
        self.assertAlmostEqual(cosine([1, 0], [0, 1]), 0)
        for bad in ([0, 0], [math.nan, 1], [1]):
            with self.assertRaises(ValueError):
                cosine([1, 0], bad)

    def test_fixed_reference_detects_drift(self):
        windows = [{"chapter": "A", "start": 0, "end": 10, "embedding": [1, 0]},
                   {"chapter": "B", "start": 10, "end": 20, "embedding": [.8, .6]},
                   {"chapter": "C", "start": 20, "end": 30, "embedding": [.6, .8]}]
        report = assess(windows, [1, 0])
        self.assertEqual(report["status"], "REVIEW")
        self.assertEqual(report["chapters"]["C"]["flagged"], 1)
        self.assertGreater(report["windows"][2]["adjacent_similarity"], .75)
        self.assertFalse(report["identity_verified"])

    def test_matching_embeddings(self):
        report = assess([{"chapter":"A","start":0,"end":10,"embedding":[1,0]}], [1,0])
        self.assertEqual(report["status"], "MATCH")
        self.assertFalse(report["production_certified"])

    def test_full_duration_matrix_and_fixture_not_certified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            audio,ref=root/"audio.wav",root/"ref.wav"
            audio.write_bytes(b"audio")
            ref.write_bytes(b"reference")
            for minutes in (5,10,15,20,30):
                duration=minutes*60
                with patch("src.narration_speaker_qa.subprocess.run") as run:
                    report=inspect_audio(audio,ref,digest(ref),
                        [{"chapter":"A","start":0,"end":duration/2},
                         {"chapter":"B","start":duration/2,"end":duration}],
                        None,embed=lambda _: [1,0],
                        probe=lambda p: {"duration_seconds":12 if p==ref else duration,
                                         "has_audio":True})
                self.assertEqual(report["status"],"REVIEW")
                self.assertEqual(report["windows"][0]["start"],0)
                self.assertEqual(report["windows"][-1]["end"],duration)
                self.assertEqual(run.call_count,len(report["windows"])+1)
                self.assertTrue(all(6<=w["end"]-w["start"]<=12.000001 for w in report["windows"]))

    def test_reference_hash_and_chapter_gap_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"audio.wav"
            p.write_bytes(b"audio")
            probe=lambda _: {"duration_seconds":12,"has_audio":True}
            with self.assertRaises(ValueError):
                inspect_audio(p,p,"0"*64,[],None,embed=lambda _: [1],probe=probe)
            with self.assertRaises(ValueError):
                inspect_audio(p,p,digest(p),[{"chapter":"A","start":1,"end":12}],
                              None,embed=lambda _: [1],probe=probe)
