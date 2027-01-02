import shutil
from unittest.mock import patch
import unittest
import tempfile
from pathlib import Path

from core import voice
from src.narration_phrase_qa import score
from src.narration_production_gate import synth_hindi_edge_candidate


class TrialDelivery(unittest.TestCase):
    def test_news_spellings_and_contrast(self):
        for lang in ("hindi", "hinglish"):
            self.assertEqual(score("ऑर्थोडॉक्स क्रिसमस के लिए तीसरा सीजफायर भी तय है।",
                                   "ओर्थोडॉक्स क्रिसमस के लिए तीसरा सीज़फ़ायर भी तय है।",
                                   language=lang)["status"], "PASS")
            self.assertEqual(score("The new year truce appears to be holding.",
                                   "The new year cruise appears to be holding.",
                                   language=lang)["status"], "REVIEW")

    def test_provider_only_final_attempt(self):
        source = "The new year truce appears to be holding."
        with tempfile.TemporaryDirectory() as d, patch.object(voice, "_synth_edge") as synth, \
                patch.object(voice, "_to_wav"):
            for attempt in (1, 3):
                synth_hindi_edge_candidate(source, "hi-IN-MadhurNeural", attempt, Path(d)/"test.wav")
            self.assertEqual(synth.call_args_list[0].args[0], source)
            self.assertEqual(synth.call_args_list[-1].args[0], source.replace("truce", "ट्रूस"))

    def test_documentary_initialism(self):
        with patch.dict("os.environ", TTS_ACRONYM_LETTER_SPELLING="1", TTS_ENGLISH_SPOKEN_FORMS="1"):
            spoken = voice._english_spoken_forms("ESA involvement")
        self.assertEqual(spoken, "E S A involvement")
        self.assertEqual(score(spoken, "ESA involvement", language="english")["status"], "PASS")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
    def test_final_card_motion(self):
        from core import editor_shorts, explainer_cards, editing_defect_qa
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            card = explainer_cards.render_card(path/"card.jpg", "Hydraulic brakes", index=8, total=9)
            video = editor_shorts._img_seg(card, 8, 7.5, path)
            self.assertEqual(editing_defect_qa.freeze_intervals(video), [])
