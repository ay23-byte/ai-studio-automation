"""Animated maps: bundled coordinates only, no borders, honest missing places."""
import shutil
import tempfile
import unittest
from pathlib import Path

from core import map_scene

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


class GazetteerTests(unittest.TestCase):
    def test_chernobyl_comes_from_the_supplement(self):
        record = map_scene.resolve_place("Chernobyl")
        self.assertIsNotNone(record)
        self.assertEqual(record["country"], "Ukraine")
        self.assertAlmostEqual(record["lat"], 51.389, places=2)

    def test_modern_names_resolve_to_gazetteer_rows(self):
        self.assertEqual(map_scene.resolve_place("Kyiv")["name"], "Kiev")
        self.assertEqual(map_scene.resolve_place("New York City")["name"], "New York")

    def test_largest_place_wins_an_ambiguous_name(self):
        self.assertGreater(map_scene.resolve_place("London")["population"], 1_000_000)

    def test_unknown_places_are_missing_not_invented(self):
        self.assertIsNone(map_scene.resolve_place("Atlantis"))
        plotted, missing = map_scene.places_for_shot(
            {"map_spec": {"places": ["Atlantis", "London"]}})
        self.assertEqual([p["label"] for p in plotted], ["London"])
        self.assertEqual(missing, ["Atlantis"])

    def test_script_coordinates_are_never_used(self):
        # A model-supplied coordinate must not move the pin: the bundled row wins.
        plotted, _missing = map_scene.places_for_shot(
            {"map_spec": {"places": [{"name": "London", "lat": 0.0, "lon": 0.0}]}})
        self.assertAlmostEqual(plotted[0]["lat"], 51.502, places=2)
        self.assertAlmostEqual(plotted[0]["lon"], -0.119, places=2)


class FrameTests(unittest.TestCase):
    def test_frame_is_full_hd_with_land_and_pins(self):
        plotted, missing = map_scene.places_for_shot(
            {"map_spec": {"places": ["London", "New York City", "Kanpur"]}})
        frame = map_scene._frame(plotted, [], "Three cities", "", missing, 1.0, 1.0)
        self.assertEqual(frame.size, (1920, 1080))
        from PIL import ImageStat
        # Land and ocean differ, and the red pins are drawn.
        colours = frame.getcolors(maxcolors=1 << 24)
        self.assertGreater(len(colours), 50)
        reds = sum(count for count, rgb in colours if rgb[0] > 180 and rgb[1] < 120 and rgb[2] < 120)
        self.assertGreater(reds, 50)

    def test_unplottable_map_renders_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            shot = {"visual_type": "map", "title": "Supply chain",
                    "chart_spec": {"labels": ["A"], "values": [1]}}
            self.assertIsNone(map_scene.render_map_scene(shot, 3, directory, "nope"))


@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg is required for the map render test")
class MapRenderTests(unittest.TestCase):
    def test_map_scene_renders_a_clip_of_the_shot_length(self):
        from core.graphic_scenes import render_graphic_scene
        with tempfile.TemporaryDirectory() as directory:
            shot = {"visual_type": "map", "title": "The reactor district",
                    "time_period": "26 April 1986",
                    "map_spec": {"places": ["Chernobyl", "Kyiv"], "route": ["Kyiv", "Chernobyl"]}}
            out = render_graphic_scene(shot, 3, directory, "map_shot")
            self.assertIsNotNone(out)
            self.assertTrue(Path(out).is_file())
            import subprocess
            duration = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
                capture_output=True, text=True, timeout=60).stdout.strip()
            self.assertAlmostEqual(float(duration), 3.0, delta=0.5)
            self.assertTrue(Path(str(out) + ".source.json").is_file())


if __name__ == "__main__":
    unittest.main()
