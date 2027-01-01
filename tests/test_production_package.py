"""The written package: brief, hooks, two-column table, packaging, audit, BOTH."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import content_qa, edit_rhythm, production_package as pp


SHORT = {
    "title": "The keeper who never left", "hook": "He stayed 23 days alone", "ending": "loop", "seconds": 18,
    "brief": {"logline": "One keeper, one light, 23 days.",
              "emotional_payoff": "Quiet awe.", "curiosity_gap": "Why did the boat never come?"},
    "hooks_options": [{"spoken": "He stayed 23 days alone.", "on_screen_text": "23 DAYS ALONE",
                       "first_frame": "keeper portrait", "recommended": True}],
    "scenes": [
        {"say": "One man kept this light burning for twenty three days. "
                "Nobody told his story before now.",
         "caption": "One man kept the light burning", "accent": "burning", "label": "",
         "image": "lighthouse keeper portrait", "keywords": ["lighthouse"], "sfx": "impact"},
        {"say": "The boat never came. The food ran out on day nine out there.",
         "caption": "The food ran out on day nine", "accent": "nine", "label": "",
         "image": "empty sea", "keywords": ["sea"], "sfx": "tick", "beat_after": 0.8},
        {"say": "But the logbook still has one line that nobody can explain today.",
         "caption": "One line nobody can explain", "accent": "nobody", "label": "",
         "image": "old logbook", "keywords": ["logbook"], "sfx": "paper"},
    ],
}

DOCUMENTARY = {
    "title": "The Reactor", "hook": "One alarm at 1:23 in the morning.", "estimated_minutes": 0.5,
    "packaging": {
        "titles": [{"text": "Why Reactor 4 Failed at 1.23 AM", "trigger": "why"},
                   {"text": "x" * 80, "trigger": "nonsense"}],
        "thumbnails": [{"concept": "control room", "text": "1:23 AM", "colors": "red and black"},
                       {"concept": "map", "text": "Reactor the Whole Night Long", "colors": "blue"}],
        "recommended": 0, "ab_test": {"a": "Title A", "b": "Title B", "metric": "CTR"}},
    "open_loops": [{"question": "Why did the test fail?", "opens_in": "sec-1", "pays_off_in": "sec-2"}],
    "fact_check_notes": ["Output figure was [VERIFY] in the source."],
    "sections": [
        {"section_id": "sec-1", "title": "The Test", "section_type": "cold_open",
         "narration": "At 1:23 in the morning the test began. Nobody understood the graph. "
                      "The reactor was unstable long before midnight fell.",
         "direction": {"purpose": "Setup and stakes", "temperature": "rising",
                       "reveals": ["The reactor was unstable long before midnight fell."],
                       "rehook": "Nobody understood the graph."},
         "visuals": [{"narration_anchor": "At 1:23 in the morning the test began.",
                      "visual_prompt": "control room at night", "visual_type": "stock", "sfx": "tick"}]},
        {"section_id": "sec-2", "title": "The Answer", "section_type": "mechanism",
         "narration": "The answer sat in the graphite tips. Chernobyl lies north of Kyiv by road.",
         "visuals": [{"narration_anchor": "Chernobyl lies north of Kyiv",
                      "visual_prompt": "animated map", "visual_type": "map",
                      "map_spec": {"places": ["Chernobyl", "Kyiv"]}}]},
    ],
}


class ShortPackageTests(unittest.TestCase):
    def setUp(self):
        self.pkg = pp.build_package(SHORT, edit_rhythm.SHORT)

    def test_table_has_exactly_two_columns(self):
        for line in self.pkg["table_markdown"].splitlines()[2:]:
            self.assertEqual(line.count("|"), 3, line)       # two columns, three pipes

    def test_brief_hooks_and_loop_are_carried(self):
        self.assertEqual(self.pkg["brief"]["curiosity_gap"], "Why did the boat never come?")
        self.assertTrue(self.pkg["hooks"]["options"][0]["recommended"])
        self.assertEqual(self.pkg["loops"][0]["question"], "Why did the boat never come?")

    def test_authored_beat_is_in_the_package(self):
        self.assertEqual(len(self.pkg["pauses"]), 1)
        self.assertIn("[beat", self.pkg["table_markdown"])

    def test_audit_rows_exist(self):
        checks = {row["check"] for row in self.pkg["audit"]}
        self.assertIn("Visual change", checks)
        self.assertIn("Re-hooks", checks)


class DocumentaryPackageTests(unittest.TestCase):
    def setUp(self):
        self.pkg = pp.build_package(DOCUMENTARY, edit_rhythm.DOCUMENTARY)

    def test_packaging_titles_are_capped_and_typed(self):
        titles = self.pkg["packaging"]["titles"]
        self.assertTrue(all(len(t["text"]) <= 60 for t in titles))
        self.assertEqual(titles[1]["trigger"], "curiosity")   # unknown trigger normalised

    def test_thumbnail_checks(self):
        thumbs = self.pkg["packaging"]["thumbnails"]
        self.assertTrue(thumbs[0]["checks"]["two_to_four_words"])
        self.assertFalse(thumbs[1]["checks"]["two_to_four_words"])

    def test_flags_and_chapters(self):
        self.assertEqual([f["kind"] for f in self.pkg["flags"]], ["VERIFY"])
        self.assertEqual(self.pkg["chapters"][0]["purpose"], "Setup and stakes")
        self.assertEqual(self.pkg["loops"][0]["question"], "Why did the test fail?")
        self.assertIsNotNone(self.pkg["loops"][0]["pays_off_at"])

    def test_table_shows_map_and_breathe(self):
        self.assertIn("Chernobyl, Kyiv", self.pkg["table_markdown"])
        self.assertIn("[BREATHE", self.pkg["table_markdown"])


class BothPlanTests(unittest.TestCase):
    def test_source_moment_is_timed_from_the_documentary(self):
        plan = pp.both_plan(DOCUMENTARY, [{
            "title": "Why it failed", "hook": "One alarm",
            "source_moment": {"section": "The Test", "anchor": "The reactor was unstable long before midnight fell."},
            "closing_line": "The full story starts at 1:23 AM."}])
        self.assertEqual(plan["posting_order"], [1])
        self.assertEqual(plan["shorts"][0]["source_at"], "0:05")
        self.assertIn("closing", pp.both_markdown(plan).casefold())


class WritesAndLimitsTests(unittest.TestCase):
    def test_write_package_creates_both_files(self):
        with tempfile.TemporaryDirectory() as directory:
            pkg = pp.write_package(directory, SHORT, edit_rhythm.SHORT)
            self.assertTrue((Path(directory) / "production_package.json").is_file())
            md = (Path(directory) / "production_package.md").read_text(encoding="utf-8")
            self.assertIn("Retention audit", md)
            saved = json.loads((Path(directory) / "production_package.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["kind"], pkg["kind"])

    def test_long_short_fits_the_raised_limits(self):
        # 90 seconds at ~2.9 words a second: 260 words must not be refused.
        scenes = [{"say": " ".join(["energy"] * 21 + [f"part{i}"]), "caption": "c", "label": "E",
                   "image": "coil", "keywords": ["coil"]} for i in range(12)]
        script = {"title": "Long but legal", "scenes": scenes}
        report = content_qa.validate_shorts_script(script, "english")
        self.assertNotEqual(report["status"], "FAIL", report["issues"])
        scenes.append(dict(scenes[0]))
        report = content_qa.validate_shorts_script({"title": "Too many", "scenes": scenes}, "english")
        self.assertEqual(report["status"], "FAIL")

    def test_cliches_are_found(self):
        self.assertIn("little did they know", pp.find_cliches("Little did they know, the reactor waited."))


class BothCommandTests(unittest.TestCase):
    def test_cmd_both_builds_documentary_then_shorts_in_plan_order(self):
        import run as runner
        from types import SimpleNamespace
        extracted = {"shorts": [{
            "title": "Why it failed", "hook": "One alarm", "category": "history",
            "source_moment": {"section": "The Test", "anchor": "The reactor was unstable long before midnight fell."},
            "closing_line": "The full story starts at 1:23 AM.",
            "scenes": [{"say": "यह एक परीक्षण वाक्य है आज के लिये बिल्कुल साफ",
                        "caption": "cap", "label": "", "image": "control room", "keywords": ["reactor"]}]}]}
        args = SimpleNamespace(topic="Chernobyl", category="auto", language="english", voice_gender="male",
                               minutes=8, shorts=3, force=True, subtitle_language=None, upload=False)
        built = []
        with patch.object(runner, "generate_longform_script", return_value=DOCUMENTARY), \
             patch("core.content_lab.convert_longform_to_shorts", return_value=extracted), \
             patch("core.content_lab.save_content_artifact", return_value="plan.json"), \
             patch.object(runner, "save_video", side_effect=[11, 12]), \
             patch.object(runner, "build_longform", side_effect=lambda *a, **k: built.append("doc") or "doc.mp4"), \
             patch.object(runner, "build_shorts", side_effect=lambda *a, **k: built.append("short") or "s.mp4"), \
             patch.object(runner, "_check_duplicate", return_value=None), \
             patch.object(runner, "_record_built", return_value=None):
            out = runner.cmd_both(args)
        self.assertEqual(out, ["doc.mp4", "s.mp4"])
        self.assertEqual(built, ["doc", "short"])


if __name__ == "__main__":
    unittest.main()
