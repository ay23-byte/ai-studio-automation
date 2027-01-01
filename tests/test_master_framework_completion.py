"""Closing the last gaps of the master production framework.

Studio Shorts run the full 15-90 s range, close framings keep the top of the
frame, the EDL and visual review record the placed sound effects and maps,
and every thumbnail path carries 2-4 bold words.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class StudioRangeTests(unittest.TestCase):
    def test_every_short_mode_covers_15_to_90_seconds(self):
        from src.studio_modes import PRODUCTION_MODES
        shorts = [m for m in PRODUCTION_MODES.values() if m.default_aspect_ratio == "9:16"]
        self.assertEqual(len(shorts), 6)
        for mode in shorts:
            self.assertEqual((mode.min_duration_seconds, mode.max_duration_seconds), (15, 90), mode.id)

    def test_a_75_second_short_is_inside_the_plan(self):
        from src.studio_modes import resolve_plan, select_mode
        from src.studio_request import validate_request
        request = validate_request({"schema_version": 2, "topic": "Decay chains explained",
                                    "content_type": "general_short", "target_duration_seconds": 75,
                                    "aspect_ratio": "9:16", "language": "english"})
        self.assertEqual(select_mode(request).id, "general_educational_short")
        plan = resolve_plan(request)
        self.assertFalse([i for i in plan["issues"] if "target_duration_seconds" in i], plan["issues"])
        physics = validate_request({"schema_version": 2, "topic": "Quantum decay",
                                    "content_type": "physics_short", "target_duration_seconds": 75,
                                    "aspect_ratio": "9:16", "language": "english"})
        self.assertEqual(select_mode(physics).id, "physics_explainer")

    def test_media_gate_accepts_75s_and_rejects_95s_portrait(self):
        from src import studio_controller, studio_quality

        def info(duration):
            return {"has_video": True, "has_audio": True, "video_codec": "h264",
                    "width": 1080, "height": 1920, "duration_seconds": duration,
                    "size_bytes": 12345}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.mp4"
            path.touch()
            with patch.object(studio_controller, "probe_streams", return_value=info(75.0)), \
                 patch.object(studio_quality, "inspect", return_value={"status": "PASS"}):
                self.assertEqual(studio_controller._media_gate(path, "general_short")["duration_seconds"], 75.0)
            with patch.object(studio_controller, "probe_streams", return_value=info(95.0)), \
                 patch.object(studio_quality, "inspect", return_value={"status": "PASS"}):
                with self.assertRaises(RuntimeError):
                    studio_controller._media_gate(path, "general_short")


class FramingHeadroomTests(unittest.TestCase):
    def test_close_framings_crop_at_most_three_percent_from_the_top(self):
        from core.cinematic_motion import _FRAMING
        for name in ("punch_in", "tight"):
            z0, _z1, _x0, _x1, y = _FRAMING[name]
            cropped_top = y * (1 - 1 / z0)
            self.assertLessEqual(cropped_top, 0.035, name)


class SoundAndMapRecordTests(unittest.TestCase):
    def test_edl_rows_carry_the_placed_sound_effects(self):
        from core.documentary_edl import build_edit_decision_list
        sections = [{"title": "Origins", "narration": "The village changed over time.",
                     "visuals": [], "_start": 0.0, "_dur": 8.0}]
        shots = [{"_chapter_index": 0, "_start": 0.0, "_dur": 8.0,
                  "narration": "The village changed over time.",
                  "visual_prompt": "Aerial village", "visual_type": "map",
                  "sfx": [{"at": 0.0, "sound": "tick"}], "_media": {"type": "video", "path": __file__}}]
        edl = build_edit_decision_list(shots, sections, 8.0, "investigative")
        self.assertEqual(edl["timeline"][0]["sfx"], [{"at": 0.0, "sound": "tick"}])

    def test_visual_review_records_map_spec_and_sfx(self):
        from PIL import Image
        from core.visual_production import build_visual_review
        with tempfile.TemporaryDirectory() as directory:
            photo = Path(directory) / "shot.jpg"
            Image.new("RGB", (320, 180), (70, 90, 110)).save(photo, quality=90)
            shots = [{"_media": {"type": "image", "path": str(photo)}, "_start": 0.0, "_dur": 4.0,
                      "visual_type": "map", "visual_prompt": "map of the region",
                      "map_spec": {"places": ["Kyiv", "Chernobyl"]},
                      "sfx": [{"at": 0.0, "sound": "impact"}]}]
            review = build_visual_review(shots, directory, sample_video_frames=False,
                                         semantic_verification=False)
            row = review["shots"][0]
            self.assertEqual(row["map_spec"], {"places": ["Kyiv", "Chernobyl"]})
            self.assertEqual(row["sfx"], [{"at": 0.0, "sound": "impact"}])


class ThumbnailWordsEverywhereTests(unittest.TestCase):
    def test_generate_variants_never_renders_the_full_title(self):
        from core import thumbnail
        from PIL import Image
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "frame.jpg"
            Image.new("RGB", (640, 360), (40, 60, 90)).save(source, quality=90)
            script = {"hook": "Nobody survived the third night alone",
                      "packaging": {"thumbnails": [{"concept": "lighthouse", "text": "23 DAYS ALONE"}]}}
            seen = []
            real_render = thumbnail._render

            def capture(base, text, channel, out, style):
                seen.append(text)
                return real_render(base, text, channel, out, style)
            with patch.object(thumbnail, "_render", side_effect=capture):
                outputs = thumbnail.generate_variants(
                    source, "The keeper who stayed alone for 23 days at sea", directory, script=script)
            self.assertEqual(len(outputs), 3)
            self.assertEqual(set(seen), {"23 DAYS ALONE"})

    def test_generate_variants_falls_back_to_short_title_words(self):
        from core import thumbnail
        self.assertEqual(thumbnail.thumbnail_words("One keeper stayed alone 23 days"), "One keeper stayed alone")


if __name__ == "__main__":
    unittest.main()
