"""The shared timing model: cuts, pauses, framings and the retention audit."""
import os
import unittest
from unittest.mock import patch

from core import edit_rhythm
from core.cinematic_motion import _FRAMING


def _words(count):
    return [f"word{i}" for i in range(count)]


class HoldLimitsTests(unittest.TestCase):
    def test_framework_defaults(self):
        with patch.dict(os.environ, {"SHORTS_MAX_VISUAL_HOLD_SECONDS": "", "LONGFORM_MAX_VISUAL_HOLD_SECONDS": ""}):
            self.assertEqual(edit_rhythm.hold_limits(edit_rhythm.SHORT), (1.0, 2.0))
            self.assertEqual(edit_rhythm.hold_limits(edit_rhythm.DOCUMENTARY), (2.5, 5.0))  # shortest is at most half the longest

    def test_env_zero_turns_extra_cuts_off(self):
        with patch.dict(os.environ, {"SHORTS_MAX_VISUAL_HOLD_SECONDS": "0"}):
            self.assertEqual(edit_rhythm.hold_limits(edit_rhythm.SHORT), (0.0, 0.0))
            words = _words(60)
            clock = edit_rhythm.WordClock.estimated(words, 2.6)
            self.assertEqual(edit_rhythm.plan_cuts(0.0, 20.0, (0.0, 0.0), edit_rhythm.cut_candidates(words, clock)), [])


class CutPlanningTests(unittest.TestCase):
    def test_no_piece_exceeds_the_longest_hold(self):
        for kind in (edit_rhythm.SHORT, edit_rhythm.DOCUMENTARY):
            words = _words(1200)
            clock = edit_rhythm.WordClock.estimated(words, 2.6 if kind == edit_rhythm.SHORT else 2.5)
            limits = edit_rhythm.hold_limits(kind)
            cuts = edit_rhythm.plan_cuts(0.0, clock.total, limits, edit_rhythm.cut_candidates(words, clock))
            edges = [0.0, *cuts, clock.total]
            longest = max(b - a for a, b in zip(edges, edges[1:]))
            self.assertLessEqual(longest, limits[1] + edit_rhythm.TOLERANCE + 1e-9, kind)

    def test_cuts_never_land_inside_an_authored_pause(self):
        words = _words(80) + ["end."]
        clock = edit_rhythm.WordClock.estimated(words, 2.6)
        cuts = edit_rhythm.plan_cuts(0.0, clock.total, (1.0, 2.0),
                                     edit_rhythm.cut_candidates(words, clock),
                                     silences=[(10.0, 10.8)])
        for cut in cuts:
            self.assertFalse(10.0 < cut < 10.8, cut)

    def test_edit_list_pieces_sum_to_the_segment(self):
        edit = edit_rhythm.edit_list(5.0, 12.5, [7.0, 10.25], 0, still=True)
        self.assertAlmostEqual(sum(row["duration"] for row in edit), 7.5, places=6)
        self.assertEqual([row["offset"] for row in edit], [0.0, 2.0, 5.25])
        self.assertTrue(all(row["framing"] in edit_rhythm.FRAMINGS for row in edit))

    def test_graphic_pictures_are_never_cut(self):
        clock_limits = (1.0, 2.0)
        self.assertEqual(edit_rhythm.segment_edit(0.0, 30.0, 0, "graphic", clock_limits), [])
        self.assertTrue(edit_rhythm.segment_edit(0.0, 30.0, 0, "still", clock_limits))

    def test_neighbouring_framings_differ_clearly_in_size(self):
        # Two framings of nearly the same size read as a mistake, not a cut.
        def size(name):
            z0, z1 = _FRAMING[name][0], _FRAMING[name][1]
            return (z0 + z1) / 2
        for pattern in (*edit_rhythm._STILL_PATTERNS, *edit_rhythm._CLIP_PATTERNS,
                        edit_rhythm.PRESENTER_PATTERN, edit_rhythm.PAGE_PATTERN):
            for first, second in zip(pattern, pattern[1:]):
                self.assertGreaterEqual(abs(size(second) - size(first)), 0.12, (first, second))

    def test_with_parallax_marks_the_middle_piece(self):
        edit = edit_rhythm.edit_list(0.0, 9.0, [3.0, 6.0], 0, still=True)
        marked = edit_rhythm.with_parallax(edit, 9.0)
        self.assertEqual(marked[1]["framing"], "parallax")
        self.assertEqual(edit[1]["framing"] != "parallax", True)   # input untouched
        self.assertEqual(edit_rhythm.with_parallax([], 8.0)[0]["framing"], "parallax")
        self.assertNotIn("parallax", [row["framing"] for row in edit_rhythm.with_parallax(edit, 2.0)])


class AuthoredPauseTests(unittest.TestCase):
    def test_shorts_beat_after_clamped_to_the_framework_range(self):
        script = {"scenes": [
            {"say": "The light failed at midnight. Then everything went dark out there.", "beat_after": 5},
            {"say": "Nobody saw it happen at all that night."},
        ]}
        pauses = edit_rhythm.authored_pauses(script, edit_rhythm.SHORT)
        self.assertEqual(len(pauses), 1)
        self.assertEqual(pauses[0]["seconds"], 1.0)
        self.assertEqual(edit_rhythm.voice_breaks(script, edit_rhythm.SHORT), {pauses[0]["after_word"]: 1.0})

    def test_documentary_reveals_become_breathing_pauses(self):
        script = {"sections": [{
            "narration": "The committee met in secret. The reactor was already unstable by then. "
                         "And the graph had warned them twice before midnight came.",
            "direction": {"reveals": ["The reactor was already unstable by then."]},
        }]}
        pauses = edit_rhythm.authored_pauses(script, edit_rhythm.DOCUMENTARY)
        self.assertEqual(len(pauses), 1)
        self.assertGreaterEqual(pauses[0]["seconds"], 2.0)
        self.assertLessEqual(pauses[0]["seconds"], 3.0)

    def test_pause_never_follows_the_final_word(self):
        script = {"scenes": [{"say": "This is the whole Short in one sentence.", "beat_after": True}]}
        self.assertEqual(edit_rhythm.authored_pauses(script, edit_rhythm.SHORT), [])

    def test_measured_clock_spans_the_authored_silence(self):
        words = "One two three four. Five six seven eight.".split()
        clock = edit_rhythm.WordClock.estimated(words, 2.0, pauses=[{"after_word": 4, "seconds": 0.8}])
        windows = edit_rhythm.pause_windows(clock, [{"after_word": 4, "seconds": 0.8}])
        self.assertEqual(len(windows), 1)
        self.assertAlmostEqual(windows[0][1] - windows[0][0], 0.8, places=5)


class AccentAndAuditTests(unittest.TestCase):
    def test_accent_prefers_the_scripted_word_then_a_number(self):
        self.assertEqual(edit_rhythm.accent_words("The food ran out on day nine".split(), "nine"), {6})
        self.assertEqual(edit_rhythm.accent_words("It happened in 1986 after lunch".split()), {3})
        self.assertEqual(edit_rhythm.accent_words("a an the of".split()), set())

    def test_audit_flags_a_hold_that_is_too_long(self):
        rows = edit_rhythm.retention_audit(edit_rhythm.SHORT, {
            "total": 30.0, "changes": [12.0], "hook_end": 2.0, "rehooks": [10.0, 20.0],
            "pauses": [], "words": 78, "requested_seconds": 30, "reveals": 0, "flags": [], "cliches": []})
        by_check = {row["check"]: row for row in rows}
        self.assertEqual(by_check["Visual change"]["status"], "FIX")
        self.assertEqual(by_check["Hook"]["status"], "PASS")

    def test_audit_deducts_authored_pauses_from_a_hold(self):
        rows = edit_rhythm.retention_audit(edit_rhythm.SHORT, {
            "total": 20.0, "changes": [9.0], "hook_end": 2.0, "rehooks": [10.0],
            "pauses": [(4.0, 4.8)], "words": 52, "requested_seconds": 20,
            "reveals": 1, "flags": [], "cliches": []})
        by_check = {row["check"]: row for row in rows}
        # 9 s raw hold, of which 0.8 s is the authored beat: still too long spoken.
        self.assertEqual(by_check["Visual change"]["status"], "FIX")
        rows = edit_rhythm.retention_audit(edit_rhythm.SHORT, {
            "total": 12.0, "changes": [2.0, 4.0, 6.0, 8.0, 10.0], "hook_end": 2.0, "rehooks": [10.0],
            "pauses": [(4.0, 4.8)], "words": 32, "requested_seconds": 12,
            "reveals": 1, "flags": [], "cliches": []})
        by_check = {row["check"]: row for row in rows}
        self.assertEqual(by_check["Visual change"]["status"], "PASS")

    def test_format_time(self):
        self.assertEqual(edit_rhythm.format_time(75), "1:15")
        self.assertEqual(edit_rhythm.format_time(75.4, tenths=True), "1:15.4")
        self.assertEqual(edit_rhythm.format_time(3725), "62:05")


if __name__ == "__main__":
    unittest.main()
