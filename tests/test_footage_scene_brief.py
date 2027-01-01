"""The shot-brief check must be reachable, and it must still refuse the wrong picture.

Documentary run 47511275321 searched 55 scenes and got footage for one. The provider
report shows what refused the rest: "271 candidate(s) found, none usable: 271 scene brief
match below 0.30". The score divided the brief's matched words by the *brief's* length, and
a six-word stock title cannot cover a twenty-five word brief — the ceiling was about 0.24,
under the floor. Nothing was wrong with the candidates.

These tests pin the measurement: a candidate that really is about the scene clears the
floor however long the brief is, a candidate that shares only boilerplate does not, and the
report says which score it measured instead of only the floor it missed.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import footage_report, footage_sources as fs
from core.footage_engine import Provider, acquire

# A real brief: one long sentence naming several things. A stock record is a short phrase.
BRIEF = ("Allied maritime blockade of Japan: Allied shipping patrols stop Japanese merchant "
         "vessels on the Pacific blockade routes, 1944 to 1945")
MATCHING = {"provider": "P", "asset_id": "1", "title": "Pacific blockade 1944",
            "description": "Wartime shipping",
            "page_url": "https://example.org/1", "licence": "CC0 1.0",
            "licence_url": "https://creativecommons.org/publicdomain/zero/1.0/"}
UNRELATED = {"provider": "P", "asset_id": "2", "title": "Beach holiday resort footage",
             "description": "Tourists on a sunny beach",
             "page_url": "https://example.org/2", "licence": "CC0 1.0",
             "licence_url": "https://creativecommons.org/publicdomain/zero/1.0/"}


class SceneBriefMeasurementTests(unittest.TestCase):
    def test_a_long_brief_caps_the_old_measure_under_the_floor(self):
        # This is the defect, kept as a regression note: coverage of the brief cannot pass.
        self.assertLess(fs._metadata_relevance(BRIEF, MATCHING), 0.30)

    def test_the_subject_measure_clears_the_floor_for_the_same_brief(self):
        self.assertGreaterEqual(fs._scene_brief_match(BRIEF, MATCHING), 0.30)

    def test_a_clip_that_shares_no_subject_with_the_brief_scores_zero(self):
        self.assertEqual(fs._scene_brief_match(BRIEF, UNRELATED), 0.0)

    def test_boilerplate_words_do_not_count_as_a_subject_match(self):
        clip = {"title": "Stock footage clip", "description": "Authentic video of the scene",
                "tags": [], "creator": ""}
        self.assertEqual(fs._scene_brief_match(BRIEF, clip), 0.0)

    def test_a_cleanroom_brief_still_refuses_a_beach_clip(self):
        self.assertLess(fs._scene_brief_match(
            "silicon wafer inside a semiconductor cleanroom", UNRELATED), 0.30)

    def test_an_empty_brief_scores_zero_rather_than_matching_everything(self):
        self.assertEqual(fs._scene_brief_match("", MATCHING), 0.0)


class SceneBriefSelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="brief_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        fs.reset_run_state()
        self.report = footage_report.begin_run(self.id())
        self.addCleanup(footage_report.end_run)
        env = patch.dict(os.environ, {"FOOTAGE_PACING_FACTOR": "0", "FOOTAGE_CANDIDATE_VISION_SCREENING": "0"})
        env.start()
        self.addCleanup(env.stop)

    def _provider(self, metadata, url="https://p/one.mp4"):
        return Provider("P", lambda query: [(url, dict(metadata))])

    def test_a_matching_clip_is_selected_where_the_old_measure_refused_it(self):
        download = lambda url, path, metadata: True
        ok = acquire(["blockade"], self.tmp / "scene.mp4", set(), scene_prompt=BRIEF,
                     providers=[self._provider(MATCHING)], download=download,
                     relevance=fs._subject_relevance, scene_match=fs._scene_brief_match,
                     report=self.report)
        self.assertTrue(ok)
        scene = self.report.to_dict()["scenes"][0]
        self.assertEqual(scene["status"], "selected")
        self.assertGreaterEqual(scene["selected"]["rank"]["scene_match"], 0.30)

    def test_an_unrelated_clip_is_still_refused_and_the_score_is_recorded(self):
        download = lambda url, path, metadata: True
        # The query matches the clip, so it survives the query-level filter and reaches
        # the shot-brief check — which is the check that must refuse it.
        ok = acquire(["beach holiday"], self.tmp / "scene.mp4", set(), scene_prompt=BRIEF,
                     providers=[self._provider(UNRELATED)], download=download,
                     relevance=fs._subject_relevance, scene_match=fs._scene_brief_match,
                     report=self.report)
        self.assertFalse(ok)
        scene = self.report.to_dict()["scenes"][0]
        self.assertEqual(scene["status"], "needs_manual_review")
        self.assertIn("scene brief match below 0.30", scene["reason"])
        # A refusal now reports the score it measured, not only the floor it missed.
        self.assertIn("best scene brief match 0.00", scene["reason"])
        self.assertEqual(scene["best_scene_match"], 0.0)


if __name__ == "__main__":
    unittest.main()
