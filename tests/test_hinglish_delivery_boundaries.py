"""Regression for General Shorts production run 53133666019."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from core.voice import _matrix_span_split
from src.narration_phrase_qa import score
from src.narration_phrase_repair import _repeated_position
from src.narration_production_gate import synth_hindi_edge_candidate


class DeliveryBoundaries(TestCase):
    def test_trailing_ellipsis_stays_in_the_english_span(self) -> None:
        hindi = "उस पल ज़बरदस्त करंट दौड़ता है,"
        for suffix in ("...", "…", "?!"):
            english = "but as long as a bird sits on one single wire" + suffix
            source = hindi + " " + english
            pieces = _matrix_span_split([(source, 0.7)], "hinglish")
            self.assertEqual(pieces, [(hindi, 0.0), (english, 0.7)])
        self.assertEqual(score("wire...", "Why are.", language="hinglish")["status"], "REVIEW")

    def test_adjacent_error_uses_a_speakable_word_without_changing_text(self) -> None:
        source = "उस पल ज़बरदस्त करंट दौड़ता है,"
        row = score(source, "उस पल्स बर्दस्त करंट दौड़ता है।", language="hinglish")
        self.assertEqual(row["status"], "REVIEW")
        first = {"qa": {"phrases": [row]}}
        self.assertIsNone(_repeated_position([first], source))
        focus = _repeated_position([first, first], source)
        with TemporaryDirectory() as tmp, patch("core.voice._synth_edge", new_callable=AsyncMock) as edge, \
                patch("core.voice._to_wav"), patch("core.voice._join"):
            detail = synth_hindi_edge_candidate(source, "hi-IN-MadhurNeural", 2, Path(tmp)/"voice.wav", focus=focus)
        self.assertEqual(detail["part_words"], [2, 1, 3])
        self.assertEqual(detail["focus"], 2)
        self.assertEqual(" ".join(c.args[0] for c in edge.await_args_list), source)
