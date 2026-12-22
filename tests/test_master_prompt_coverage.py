"""Every remaining deliverable of the master prompt, end to end in code.

Project details in, assumptions listed, design system stated, MUSIC labelled,
[BREATHE] as its own row, chapter timestamps and re-hooks, the open-loop
tracker, per-chapter visual coverage, the strategic brief, expanded
packaging, software/export notes, Shorts social copy and the documentary bonus.
"""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core import edit_rhythm
from core.production_package import build_package, both_plan, both_markdown, packaging_for, render_markdown


SHORT = {
    "title": "The keeper who never left", "hook": "He stayed 23 days alone", "ending": "loop", "seconds": 18,
    "tags": ["lighthouse", "history"],
    "brief": {"logline": "One keeper, one light, 23 days.",
              "emotional_payoff": "Quiet awe.", "curiosity_gap": "Why did the boat never come?"},
    "hooks_options": [{"spoken": "He stayed 23 days alone.", "on_screen_text": "23 DAYS ALONE",
                       "first_frame": "keeper portrait", "recommended": True}],
    "scenes": [
        {"say": "One man kept this light burning for twenty three days. Nobody told his story before now.",
         "caption": "One man kept the light burning", "accent": "burning", "label": "",
         "image": "lighthouse keeper portrait", "keywords": ["lighthouse"], "sfx": "impact", "delivery_cue": "[lower voice]"},
        {"say": "The boat never came. The food ran out on day nine out there.",
         "caption": "The food ran out on day nine", "accent": "nine", "label": "",
         "image": "empty sea", "keywords": ["sea"], "sfx": "tick", "beat_after": 0.8},
    ],
}

DOCUMENTARY = {
    "title": "The Reactor", "hook": "One alarm at 1:23 in the morning.", "estimated_minutes": 0.5,
    "description": "Why reactor 4 failed in 1986. The test, the graph, the graphite tips.",
    "tags": ["chernobyl", "reactor"],
    "brief": {"logline": "One graph nobody believed.", "emotional_promise": "Dread in an ordinary room.",
              "curiosity_gap": "Why did the test fail?", "angle_advantage": "It follows the graph, not the folklore."},
    "pinned_comment": "What would you have done at 1:23 AM?",
    "end_screen_teaser": "Next film opens the sealed inquiry file.",
    "packaging": {
        "titles": [{"text": "The Night Reactor 4 Died", "trigger": "taboo"},
                   {"text": "What the Graph Knew First", "trigger": "secret"},
                   {"text": "1:23 AM: The Test Begins", "trigger": "hidden truth"}],
        "thumbnails": [{"subject": "operator", "expression": "stunned stare", "framing": "close-up",
                        "background": "red alarm wall", "text": "1:23 AM", "text_color": "white",
                        "one_glance_story": "the night the alarm rang"}],
        "recommended": 0, "ab_test": {"a": "Title A", "b": "Title B", "metric": "CTR"}},
    "open_loops": [{"question": "Why did the test fail?", "opens_in": "sec-1", "pays_off_in": "sec-2"}],
    "sections": [
        {"section_id": "sec-1", "title": "The Test", "section_type": "cold_open",
         "music_cue": "sparse pulse, rising strings, silence before the reveal",
         "narration": "At 1:23 in the morning the test began. Nobody understood the graph. "
                      "The reactor was unstable long before midnight fell.",
         "direction": {"purpose": "Setup and stakes", "temperature": "rising",
                       "reveals": ["The reactor was unstable long before midnight fell."],
                       "rehook": "Nobody understood the graph."},
         "visuals": [{"narration_anchor": "At 1:23 in the morning the test began.",
                      "visual_prompt": "control room at night", "visual_type": "stock", "sfx": "tick", "delivery_cue": "slow down"},
                     {"narration_anchor": "Nobody understood the graph.",
                      "visual_prompt": "operator logbook page", "visual_type": "document",
                      "on_screen_text": "01:23:04 test began"},
                     {"narration_anchor": "The reactor was unstable long before midnight fell.",
                      "visual_prompt": "animated map of the region", "visual_type": "map",
                      "map_spec": {"places": ["Chernobyl", "Kyiv"]}}]},
        {"section_id": "sec-2", "title": "The Answer", "section_type": "mechanism",
         "narration": "The answer sat in the graphite tips. Chernobyl lies north of Kyiv by road.",
         "direction": {"purpose": "Mechanism", "temperature": "release", "reveals": [], "rehook": ""},
         "visuals": [{"narration_anchor": "Chernobyl lies north of Kyiv",
                      "visual_prompt": "animated map", "visual_type": "map",
                      "map_spec": {"places": ["Chernobyl", "Kyiv"]},
                      "on_screen_text": "Kyiv to Chernobyl: 130 km"},
                     {"narration_anchor": "The answer sat in the graphite tips.",
                      "visual_prompt": "graphite rod macro", "visual_type": "stock"}]},
    ],
}


class AssumptionsAndDesignTests(unittest.TestCase):
    def test_defaults_are_listed_not_silent(self):
        pkg = build_package(SHORT, edit_rhythm.SHORT)
        self.assertGreaterEqual(len(pkg["assumptions"]), 4)
        self.assertTrue(any("YouTube Shorts" in row for row in pkg["assumptions"]))
        self.assertTrue(any("none supplied" in row for row in pkg["assumptions"]))

    def test_supplied_details_replace_the_assumptions(self):
        script = copy.deepcopy(SHORT)
        script["project_details"] = {"platform": "TikTok, Reels", "tone": "hushed"}
        pkg = build_package(script, edit_rhythm.SHORT)
        rows = " ".join(pkg["assumptions"])
        self.assertIn("TikTok, Reels", rows)
        self.assertIn("hushed", rows)

    def test_design_system_defaults_and_brand_override(self):
        pkg = build_package(SHORT, edit_rhythm.SHORT)
        self.assertEqual(pkg["design_system"]["colors"], ["#FFD400", "#0B1220", "#F5F1E8"])
        self.assertIn("bundled", pkg["design_system"]["headline_font"])
        script = copy.deepcopy(SHORT)
        script["project_details"] = {"brand_colors": "#112233, #445566", "brand_fonts": "Archivo, Inter"}
        design = build_package(script, edit_rhythm.SHORT)["design_system"]
        self.assertEqual(design["colors"][:2], ["#112233", "#445566"])
        self.assertEqual((design["headline_font"], design["body_font"]), ("Archivo", "Inter"))
        self.assertIn("[RECREATION]", design["fallbacks"])


class ShortSocialTests(unittest.TestCase):
    def setUp(self):
        self.pkg = build_package(SHORT, edit_rhythm.SHORT)

    def test_caption_five_hashtags_pinned_and_cover(self):
        social = self.pkg["social"]
        self.assertTrue(social["caption"])
        self.assertEqual(len(social["hashtags"]), 5)
        self.assertTrue(all(tag.startswith("#") and " " not in tag for tag in social["hashtags"]))
        self.assertIn("?", social["pinned_comment"])
        cover = social["cover_frame"]
        self.assertLessEqual(len(cover["text"].split()), 4)
        self.assertNotEqual(cover["text"], SHORT["title"])
        self.assertEqual(cover["concept"], "keeper portrait")

    def test_scene_delivery_cue_is_printed_not_spoken(self):
        first_row = self.pkg["table_markdown"].splitlines()[2]
        self.assertIn("[lower voice]", first_row)
        self.assertNotIn("[lower voice]", SHORT["scenes"][0]["say"])

    def test_sound_off_hook_is_audited(self):
        rows = {row["check"]: row for row in self.pkg["audit"]}
        self.assertEqual(rows["Sound-off hook"]["status"], "PASS")

    def test_markdown_carries_the_social_section(self):
        md = render_markdown(self.pkg)
        self.assertIn("## Social post", md)
        self.assertIn("Hashtags:", md)
        self.assertIn("Cover frame:", md)
        self.assertIn("## Assumptions", md)
        self.assertIn("## Design system", md)


class DocumentaryDeliverableTests(unittest.TestCase):
    def setUp(self):
        self.pkg = build_package(DOCUMENTARY, edit_rhythm.DOCUMENTARY)

    def test_strategic_brief_once_with_angle_advantage(self):
        self.assertEqual(self.pkg["brief"]["angle_advantage"], "It follows the graph, not the folklore.")
        self.assertEqual(render_markdown(self.pkg).casefold().count("angle advantage"), 1)

    def test_chapters_carry_timestamps_and_rehook_times(self):
        chapter = self.pkg["chapters"][0]
        self.assertEqual(chapter["start"], "0:00")
        self.assertTrue(chapter["rehook_at"])
        md = render_markdown(self.pkg)
        self.assertIn("re-hook at", md)
        self.assertIn("## Open-loop tracker", md)
        self.assertIn("| Question | Opens | Pays off |", md)

    def test_breathe_is_its_own_music_only_row(self):
        rows = [line for line in self.pkg["table_markdown"].splitlines() if "[BREATHE" in line]
        self.assertEqual(len(rows), 1)
        self.assertIn("MUSIC only, no VO", rows[0])
        self.assertEqual(rows[0].count("|"), 3)

    def test_music_and_delivery_cues_are_labelled(self):
        first_row = self.pkg["table_markdown"].splitlines()[2]
        # The beat's own cue wins over the section-temperature default.
        self.assertIn("[slow down]", first_row)
        self.assertIn("MUSIC: sparse pulse", first_row)
        script = copy.deepcopy(DOCUMENTARY)
        del script["sections"][0]["visuals"][0]["delivery_cue"]
        fallback = build_package(script, edit_rhythm.DOCUMENTARY)["table_markdown"].splitlines()[2]
        self.assertIn("[energetic pace]", fallback)   # temperature "rising" default

    def test_chapter_visuals_audit_passes_when_covered(self):
        rows = {row["check"]: row for row in self.pkg["audit"]}
        self.assertEqual(rows["Chapter visuals"]["status"], "PASS", rows["Chapter visuals"])

    def test_chapter_visuals_audit_flags_missing_kinds(self):
        script = copy.deepcopy(DOCUMENTARY)
        script["sections"][0]["visuals"] = script["sections"][0]["visuals"][:1]   # stock only
        pkg = build_package(script, edit_rhythm.DOCUMENTARY)
        rows = {row["check"]: row for row in pkg["audit"]}
        self.assertEqual(rows["Chapter visuals"]["status"], "FIX")
        self.assertIn("The Test", rows["Chapter visuals"]["result"])

    def test_bonus_post_copy(self):
        bonus = self.pkg["bonus"]
        self.assertEqual(len(bonus["description_lines"]), 2)
        self.assertIn("chernobyl", bonus["keywords"])
        self.assertEqual(bonus["pinned_comment"], "What would you have done at 1:23 AM?")
        self.assertEqual(bonus["end_screen_teaser"], "Next film opens the sealed inquiry file.")
        self.assertIn("## Bonus post copy", render_markdown(self.pkg))

    def test_software_notes_and_export_settings(self):
        script = copy.deepcopy(DOCUMENTARY)
        script["project_details"] = {"editing_software": "Premiere Pro"}
        pkg = build_package(script, edit_rhythm.DOCUMENTARY)
        notes = pkg["software_notes"]
        self.assertGreaterEqual(len(notes["tips"]), 6)
        self.assertIn("Premiere Pro", notes["tips"][-1])
        self.assertIn("-14 LUFS", notes["export"]["loudness"])
        self.assertIn("1080", notes["export"]["resolution"])
        self.assertIn("Software & export notes", render_markdown(pkg))


class PackagingTaxonomyTests(unittest.TestCase):
    def test_master_triggers_and_synonym_mapping(self):
        script = {"title": "T", "packaging": {"titles": [
            {"text": "One", "trigger": "taboo"}, {"text": "Two", "trigger": "secret"},
            {"text": "Three", "trigger": "hidden truth"}]}}
        triggers = [row["trigger"] for row in packaging_for(script, edit_rhythm.DOCUMENTARY)["titles"]]
        self.assertEqual(triggers, ["taboo", "taboo", "mystery"])

    def test_thumbnail_concept_fields_survive(self):
        thumbs = packaging_for(DOCUMENTARY, edit_rhythm.DOCUMENTARY)["thumbnails"]
        self.assertEqual(thumbs[0]["subject"], "operator")
        self.assertEqual(thumbs[0]["one_glance_story"], "the night the alarm rang")
        md = render_markdown(build_package(DOCUMENTARY, edit_rhythm.DOCUMENTARY))
        self.assertIn("one-glance story: the night the alarm rang", md)
        self.assertIn("stunned stare", md)


class ProjectDetailsPlumbingTests(unittest.TestCase):
    def test_block_labels_fields_and_caps_key_facts(self):
        from core.script_engine import _clean_project_details, _project_details_block
        cleaned = _clean_project_details({"tone": "investigative", "key_facts": "x" * 3000, "bogus": "no"})
        self.assertNotIn("bogus", cleaned)
        self.assertEqual(len(cleaned["key_facts"]), 2500)
        block = _project_details_block(cleaned)
        self.assertIn("Tone (max 2 words): investigative", block)
        self.assertIn("PROJECT DETAILS", block)
        self.assertEqual(_project_details_block(None), "")

    def test_run_cli_helpers(self):
        import argparse
        import run as runner
        self.assertEqual(runner._project_details(SimpleNamespace(tone="dramatic", platform="Reels")),
                         {"platform": "Reels", "tone": "dramatic"})
        self.assertIsNone(runner._project_details(SimpleNamespace()))
        parser = argparse.ArgumentParser()
        runner._add_project_args(parser)
        args = parser.parse_args(["--tone", "hushed", "--brand-colors", "#FFD400"])
        self.assertEqual(args.tone, "hushed")
        self.assertEqual(args.brand_colors, "#FFD400")
        self.assertIsNone(args.cta)

    def test_prompts_carry_the_new_fields(self):
        from core.script_engine import LONGFORM_PROMPT, SHORTS_PROMPT
        self.assertIn('"cover"', SHORTS_PROMPT)
        self.assertIn('"hashtags"', SHORTS_PROMPT)
        self.assertIn("foreground / midground / background", SHORTS_PROMPT)
        self.assertIn("angle_advantage", LONGFORM_PROMPT)
        self.assertIn("one_glance_story", LONGFORM_PROMPT)
        self.assertIn('"music_cue"', LONGFORM_PROMPT)
        self.assertIn("end_screen_teaser", LONGFORM_PROMPT)
        self.assertIn("contrast|mystery|stakes|taboo", LONGFORM_PROMPT)
        self.assertIn("cliffhanger that the first line re-opens", SHORTS_PROMPT)
        self.assertIn('"delivery_cue"', SHORTS_PROMPT)
        self.assertIn('"delivery_cue"', LONGFORM_PROMPT)
        self.assertIn("foreground / midground / background layers inside the visual_prompt", LONGFORM_PROMPT)

    def test_cmd_both_passes_details_and_stamps_shorts(self):
        import run as runner
        captured = {}

        def fake_doc(*args, **kwargs):
            captured["doc_kwargs"] = kwargs
            return DOCUMENTARY

        def fake_build_shorts(script, *args, **kwargs):
            captured["short_script"] = script
            return "s.mp4"
        extracted = {"shorts": [{
            "title": "Why it failed", "hook": "One alarm",
            "source_moment": {"section": "The Test", "anchor": "The reactor was unstable long before midnight fell."},
            "closing_line": "The full story starts at 1:23 AM.",
            "scenes": [{"say": "यह एक परीक्षण वाक्य है आज के लिये बिल्कुल साफ",
                        "caption": "cap", "label": "", "image": "control room", "keywords": ["reactor"]}]}]}
        args = SimpleNamespace(topic="Chernobyl", category="auto", language="english", voice_gender="male",
                               minutes=8, shorts=3, force=True, subtitle_language=None, upload=False,
                               tone="investigative", brand_colors="#FF3B30")
        with patch.object(runner, "generate_longform_script", side_effect=fake_doc), \
             patch("core.content_lab.convert_longform_to_shorts", return_value=extracted), \
             patch("core.content_lab.save_content_artifact", return_value="plan.json"), \
             patch.object(runner, "save_video", side_effect=[21, 22]), \
             patch.object(runner, "build_longform", return_value="doc.mp4"), \
             patch.object(runner, "build_shorts", side_effect=fake_build_shorts), \
             patch.object(runner, "_check_duplicate", return_value=None), \
             patch.object(runner, "_record_built", return_value=None):
            runner.cmd_both(args)
        self.assertEqual(captured["doc_kwargs"]["project_details"],
                         {"tone": "investigative", "brand_colors": "#FF3B30"})
        self.assertEqual(captured["short_script"]["project_details"]["platform"], "YouTube Shorts")
        self.assertEqual(captured["short_script"]["project_details"]["tone"], "investigative")


class BothPlanTests(unittest.TestCase):
    def test_reason_and_standalone_hook_per_short(self):
        plan = both_plan(DOCUMENTARY, [{
            "title": "Why it failed", "hook": "One alarm at 1:23",
            "source_moment": {"section": "The Test", "anchor": "The reactor was unstable long before midnight fell."},
            "closing_line": "The full story starts at 1:23 AM."}])
        row = plan["shorts"][0]
        self.assertTrue(row["reason"])
        self.assertEqual(row["standalone_hook"], "One alarm at 1:23")
        self.assertIn(row["reason"], both_markdown(plan))


if __name__ == "__main__":
    unittest.main()
