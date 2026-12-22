"""Original synthesised sounds: names in, placed audio out, nothing to license."""
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from core import sound_effects


class PaletteTests(unittest.TestCase):
    def test_every_palette_sound_is_quiet_and_finite(self):
        for name in sound_effects.PALETTE:
            data = sound_effects.samples(name)
            self.assertGreater(len(data), 1000, name)
            peak = max(abs(v) for v in data) / 32768
            self.assertLessEqual(peak, 0.25, name)         # effects sit under the voice

    def test_sound_for_reads_plain_words(self):
        self.assertEqual(sound_effects.sound_for("soft paper rustle"), "paper")
        self.assertEqual(sound_effects.sound_for("camera flash"), "shutter")
        self.assertEqual(sound_effects.sound_for("rising tone"), "riser")
        self.assertEqual(sound_effects.sound_for("subtle impact"), "impact")
        self.assertIsNone(sound_effects.sound_for("low tape hum"))
        self.assertIsNone(sound_effects.sound_for(""))
        self.assertEqual(sound_effects.sound_for("tick"), "tick")


class TrackTests(unittest.TestCase):
    def test_track_is_exactly_the_film_length_with_sound_at_each_cue(self):
        with tempfile.TemporaryDirectory() as directory:
            path = sound_effects.write_track([(1.0, "tick"), (3.0, "paper")], 5.0, Path(directory) / "fx.wav")
            with wave.open(str(path)) as wav:
                self.assertEqual(wav.getnframes() / wav.getframerate(), 5.0)
                data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2") / 32768
            rate = 48000
            self.assertGreater(np.abs(data[int(1.0 * rate):int(1.2 * rate)]).max(), 0.03)
            self.assertGreater(np.abs(data[int(3.0 * rate):int(3.4 * rate)]).max(), 0.03)
            self.assertLess(np.abs(data[int(1.8 * rate):int(2.4 * rate)]).max(), 0.001)   # quiet between cues

    def test_riser_starts_before_its_cue_and_impact_gets_the_moment(self):
        cues = sound_effects.spaced([(9.0, "riser"), (10.4, "impact"), (10.5, "whoosh")])
        self.assertIn((9.0, "riser"), cues)
        self.assertIn((10.4, "impact"), cues)
        self.assertNotIn((10.5, "whoosh"), cues)

    def test_impacts_are_sparse(self):
        cues = sound_effects.spaced([(0.0, "impact"), (2.0, "impact"), (20.0, "impact")])
        self.assertEqual([t for t, name in cues if name == "impact"], [0.0, 20.0])

    def test_unknown_sounds_are_dropped(self):
        self.assertEqual(sound_effects.spaced([(1.0, "explosion")]), [])


if __name__ == "__main__":
    unittest.main()
