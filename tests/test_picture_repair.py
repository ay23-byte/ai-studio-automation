"""A picture the final audit would refuse is replaced before the edit, not after the render.

Production build 43681187522 found footage for 89 of 89 scenes, rendered 19 min 26 s, and was
then refused because eight chosen clips were almost black.
"""
import inspect
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from core import pipeline
from core.pipeline import repair_unusable_pictures


def _shot(path, repairable=True, seconds=8.0):
    shot = {"_media": {"type": "video", "path": path}, "_dur": seconds, "narration": "mirror segments"}
    if repairable:
        shot["_picture_repair"] = {"keywords": ["webb mirror"], "brief": "webb mirror", "chapter": 0, "beat": 1}
    return shot


class RepairTests(unittest.TestCase):
    def check(self, path, _seconds):
        return "Visual is severely underexposed." if "dark" in str(path) else None

    def test_good_pictures_are_left_alone(self):
        timeline = [_shot("a.mp4"), _shot("b.mp4")]
        calls = []
        records = repair_unusable_pictures(timeline, lambda *args: calls.append(args), check=self.check)
        self.assertEqual(records, [])
        self.assertEqual(calls, [])
        self.assertEqual(timeline[0]["_media"]["path"], "a.mp4")

    def test_a_dark_clip_is_replaced_by_the_next_asset(self):
        timeline = [_shot("a.mp4"), _shot("dark1.mp4")]
        records = repair_unusable_pictures(
            timeline, lambda shot, problem, attempt: {"type": "video", "path": "fine.mp4"}, check=self.check)
        self.assertEqual(timeline[1]["_media"]["path"], "fine.mp4")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["shot"], 2)
        self.assertTrue(records[0]["resolved"])
        self.assertEqual(records[0]["attempts"], 1)
        self.assertEqual(records[0]["original"], "dark1.mp4")

    def test_a_dark_replacement_is_measured_too_and_replaced_again(self):
        answers = iter([{"type": "video", "path": "dark2.mp4"}, None,
                        {"type": "image", "path": "card.jpg", "project_graphic": True}])
        timeline = [_shot("dark1.mp4")]
        records = repair_unusable_pictures(timeline, lambda *args: next(answers), check=self.check)
        self.assertEqual(timeline[0]["_media"]["path"], "card.jpg")
        self.assertTrue(records[0]["resolved"])
        self.assertEqual(records[0]["attempts"], 3)

    def test_nothing_left_to_try_is_reported_as_unresolved(self):
        timeline = [_shot("dark1.mp4")]
        records = repair_unusable_pictures(timeline, lambda *args: None, check=self.check)
        self.assertFalse(records[0]["resolved"])
        self.assertEqual(records[0]["remaining_problem"], "Visual is severely underexposed.")
        self.assertEqual(timeline[0]["_media"]["path"], "dark1.mp4")

    def test_a_failing_replacement_call_does_not_stop_the_repair(self):
        def replace(shot, problem, attempt):
            if attempt == 1:
                raise RuntimeError("provider down")
            return {"type": "video", "path": "fine.mp4"}
        timeline = [_shot("dark1.mp4")]
        records = repair_unusable_pictures(timeline, replace, check=self.check)
        self.assertTrue(records[0]["resolved"])

    def test_malformed_replacements_do_not_overwrite_original(self):
        timeline = [_shot("dark1.mp4")]
        answers = iter([{"type": "video"}, {"path": "fine.mp4"}, "invalid"])
        records = repair_unusable_pictures(
            timeline, lambda *args: next(answers), check=self.check)
        self.assertFalse(records[0]["resolved"])
        self.assertEqual(records[0]["attempts"], 3)
        self.assertEqual(timeline[0]["_media"]["path"], "dark1.mp4")

    def test_exposure_defects_pivot_the_replacement_search_brief(self):
        from core.pipeline import replacement_search_brief
        plan = {"brief": "hubble servicing mission spacewalk"}
        dark = replacement_search_brief(plan, "Visual is severely underexposed.")
        self.assertIn("hubble servicing mission spacewalk", dark)
        self.assertIn("well lit", dark)
        self.assertIn("not dark", dark)
        bright = replacement_search_brief(plan, "Visual is severely overexposed.")
        self.assertIn("balanced lighting", bright)
        # Non-exposure defects keep the beat's own brief unchanged.
        size = replacement_search_brief(plan, "Sampled visual is 320×240, below the floor.")
        self.assertEqual(size, "hubble servicing mission spacewalk")

    def test_presenter_title_and_graphic_shots_are_not_touched(self):
        timeline = [_shot("dark_title.mp4", repairable=False)]
        self.assertEqual(repair_unusable_pictures(timeline, lambda *args: self.fail("called"), check=self.check), [])

    def test_the_default_check_is_the_audit_rule_on_real_files(self):
        with tempfile.TemporaryDirectory() as folder:
            dark, fine, small = Path(folder) / "night.png", Path(folder) / "fine.png", Path(folder) / "small.png"
            Image.new("RGB", (1280, 720), (2, 2, 2)).save(dark)
            Image.effect_noise((1280, 720), 60).convert("RGB").save(fine)
            Image.effect_noise((480, 270), 60).convert("RGB").save(small)
            timeline = [_shot(str(dark)), _shot(str(fine)), _shot(str(small))]
            for shot in timeline:
                shot["_media"]["type"] = "image"
            records = repair_unusable_pictures(
                timeline, lambda shot, problem, attempt: {"type": "image", "path": str(fine)})
        self.assertEqual([item["shot"] for item in records], [1, 3])
        self.assertIn("underexposed", records[0]["problem"])
        self.assertIn("480×270", records[1]["problem"])
        self.assertTrue(all(item["resolved"] for item in records))


class PipelineWiringTests(unittest.TestCase):
    def setUp(self):
        text = Path(inspect.getsourcefile(pipeline)).read_text(encoding="utf-8")
        self.source = text[text.index("def build_longform("):]

    def test_the_repair_runs_before_the_fallback_report_and_the_edit(self):
        repair = self.source.index("repair_unusable_pictures(shot_timeline, replace_picture)")
        self.assertLess(repair, self.source.index("explainer_cards.write_fallback_report("))
        self.assertLess(repair, self.source.index("build_edit_decision_list("))
        self.assertLess(repair, self.source.index("audit_visual_consistency(visual_report, bd)"))

    def test_an_unresolved_picture_stops_the_build_before_the_render_with_a_reason(self):
        self.assertIn("Refusing to render a film that the picture audit would reject.", self.source)
        from core.failure_category import classify_failure
        message = ("No usable footage for 1 shot(s): the picture found is unusable and no replacement exists "
                   "(shot 36: Visual is severely underexposed.). Refusing to render a film that the picture "
                   "audit would reject.")
        self.assertEqual(classify_failure(message)["category"], "asset_shortage")

    def test_a_replacement_card_counts_as_a_fallback_card(self):
        self.assertIn('fallback_state["cards"].append(str(card))', self.source)
        self.assertIn('"project_graphic": True', self.source)


class RightsRepairTests(unittest.TestCase):
    """repair_blocked_rights: blocked licence rows are replaced before render."""

    def _write_rows(self, root, rows):
        import csv
        from core.asset_licensing import CSV_FIELDS
        with (root / "licenses.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row.get(key, "") for key in CSV_FIELDS})

    def _row(self, shot_id, status, fallback="false"):
        return {"shot_id": shot_id, "use_status": status, "fallback_required": fallback}

    def test_clean_register_needs_no_rebuild_and_no_replacement(self):
        from core.pipeline import repair_blocked_rights
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_rows(root, [self._row("shot_0001", "eligible_pending_human_review")])
            timeline = [{"_media": {"type": "video", "path": "a.mp4"}}]
            records, report, remaining = repair_blocked_rights(
                timeline, root, lambda *a: self.fail("replace called"), build=lambda: self.fail("build called"))
            self.assertEqual((records, report, remaining), ([], None, []))

    def test_fetch_replacement_resolves_after_the_verifying_rebuild(self):
        from core.pipeline import repair_blocked_rights
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_rows(root, [self._row("shot_0001", "blocked", "true")])
            timeline = [{"_media": {"type": "video", "path": "dark.mp4"}}]
            attempts = []

            def replace(shot, problem, attempt):
                attempts.append(attempt)
                return {"type": "video", "path": "clean.mp4"}

            def build():
                self._write_rows(root, [self._row("shot_0001", "eligible_pending_human_review")])
                return {"asset_count": 1}

            records, report, remaining = repair_blocked_rights(timeline, root, replace, build=build)
            self.assertEqual(attempts, [1])
            self.assertEqual(timeline[0]["_media"]["path"], "clean.mp4")
            self.assertEqual(remaining, [])
            self.assertTrue(records[0]["resolved"])
            self.assertEqual(report, {"asset_count": 1})

    def test_still_blocked_after_fetch_falls_back_to_the_card_round(self):
        from core.pipeline import repair_blocked_rights
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_rows(root, [self._row("shot_0001", "blocked", "true")])
            timeline = [{"_media": {"type": "video", "path": "bad.mp4"}, "narration": "x"}]
            attempts = []

            def replace(shot, problem, attempt):
                attempts.append(attempt)
                if attempt == 1:
                    return {"type": "video", "path": "also_blocked.mp4"}
                return {"type": "image", "path": "card.jpg", "project_graphic": True}

            state = {"first": True}

            def build():
                # The first rebuild still blocks (fetch clip had no licence);
                # after the card swap the register is clean.
                if state["first"]:
                    state["first"] = False
                    self._write_rows(root, [self._row("shot_0001", "blocked", "true")])
                else:
                    self._write_rows(root, [self._row("shot_0001", "eligible_pending_human_review")])
                return {"asset_count": 1}

            records, report, remaining = repair_blocked_rights(timeline, root, replace, build=build)
            self.assertEqual(attempts, [1, 2])
            self.assertEqual(timeline[0]["_media"]["path"], "card.jpg")
            self.assertEqual(remaining, [])
            self.assertTrue(all(r["resolved"] for r in records))

    def test_exhausted_replacement_reports_remaining_and_fails_closed(self):
        from core.pipeline import repair_blocked_rights
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_rows(root, [self._row("shot_0001", "blocked", "true")])
            timeline = [{"_media": {"type": "video", "path": "bad.mp4"}}]

            def replace(shot, problem, attempt):
                return None

            def build():
                self._write_rows(root, [self._row("shot_0001", "blocked", "true")])
                return {"asset_count": 1}

            records, report, remaining = repair_blocked_rights(timeline, root, replace, build=build)
            self.assertEqual(remaining, ["shot_0001"])
            self.assertFalse(records[-1]["resolved"])
            self.assertEqual(timeline[0]["_media"]["path"], "bad.mp4")

    def test_rights_repair_precedes_the_visual_dossier_build(self):
        # run30: rights replacements after the dossier made the render's path
        # verification refuse shot4 - the dossier must record the timeline as
        # it stands AFTER every replacement pass.
        import inspect
        from core import pipeline
        source = inspect.getsource(pipeline)
        repair_at = source.index("= repair_blocked_rights(")
        dossier_at = source.index("visual_report = build_visual_review(")
        self.assertLess(repair_at, dossier_at)

    def test_ai_presenter_terms_status_is_not_repaired(self):
        from core.pipeline import licence_row_repairable
        self.assertFalse(licence_row_repairable(
            {"use_status": "ai_reconstruction_disclosure_and_terms_review",
             "fallback_required": "false"}))
        self.assertTrue(licence_row_repairable(
            {"use_status": "ai_reconstruction_disclosure_and_terms_review",
             "fallback_required": "true"}))
        self.assertTrue(licence_row_repairable({"use_status": "blocked"}))
        self.assertTrue(licence_row_repairable(
            {"use_status": "eligible_pending_human_review", "fallback_required": "true"}))
        self.assertFalse(licence_row_repairable(
            {"use_status": "eligible_pending_human_review", "fallback_required": "false"}))

    def test_blocked_project_graphic_card_is_repaired(self):
        """run31: a blocked row behind a project-graphic card escaped the
        repair (the target scan skipped those shots) and failed the package.

        The scan must see exactly the rows the package counts — every
        register row — regardless of the media's project_graphic flag.
        """
        import json as _json
        from core.asset_licensing import build_licence_register, package_blocks_use
        from core.pipeline import repair_blocked_rights
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # A card whose sidecar lost the project-graphic contract fields:
            # the register blocks it (no licence, not AI, no font terms).
            broken = root / "broken.jpg"
            broken.write_bytes(b"image-bytes")
            broken.with_suffix(".jpg.source.json").write_text(
                _json.dumps({"provider": "some forgotten renderer"}), encoding="utf-8")
            timeline = [{"_media": {"type": "image", "path": str(broken),
                                    "project_graphic": True},
                         "narration": "x", "_start": 0.0}]
            initial = build_licence_register(timeline, root)
            self.assertEqual(initial["blocked_count"], 1)

            def replace(shot, problem, attempt):
                fixed = root / f"fixed{attempt}.jpg"
                fixed.write_bytes(b"image-bytes")
                fixed.with_suffix(".jpg.source.json").write_text(_json.dumps({
                    "provider": "LabLens/AI Studio local graphic renderer",
                    "asset_type": "programmatic_graphic", "ai_generated": False,
                    "font_licence": "SIL Open Font License 1.1 (Noto Sans)",
                    "font_licence_url": "https://openfontlicense.org"}), encoding="utf-8")
                return {"type": "image", "path": str(fixed), "project_graphic": True}

            records, _report, remaining = repair_blocked_rights(timeline, root, replace)
            self.assertEqual(remaining, [])
            self.assertTrue(records and records[0]["resolved"],
                            "a blocked card row must be a repair target")
            rows = [dict(row) for row in
                    __import__("csv").DictReader((root / "licenses.csv").open(
                        encoding="utf-8-sig"))]
            self.assertFalse([row for row in rows if package_blocks_use(row)],
                             "no row the package blocks may remain")

    def test_package_and_pipeline_share_one_block_rule(self):
        """The package must call the same predicate the pipeline repairs by."""
        package = (Path(__file__).resolve().parents[1]
                   / "scripts" / "package_longform_review.py").read_text(encoding="utf-8")
        self.assertIn("from core.asset_licensing import package_blocks_use", package)
        self.assertIn("elif package_blocks_use(row):", package)
        pipeline = (Path(__file__).resolve().parents[1] / "core" / "pipeline.py").read_text(
            encoding="utf-8")
        self.assertIn("return package_blocks_use(row)", pipeline)

    def test_clamp_shot_display_text_covers_titles(self):
        """The editorial QA reads on_screen_text OR title; clamp both."""
        from core.pipeline import clamp_shot_display_text
        shots = [{"title": "T" * 49, "on_screen_text": ""},
                 {"on_screen_text": "O" * 50},
                 {"title": "short", "on_screen_text": "fine"}]
        clamp_shot_display_text(shots)
        self.assertLessEqual(len(shots[0]["title"]), 42)
        self.assertLessEqual(len(shots[1]["on_screen_text"]), 42)
        self.assertEqual((shots[2]["title"], shots[2]["on_screen_text"]),
                         ("short", "fine"))

    def test_pre_render_rights_gate_runs_before_the_render(self):
        """The package-predicate gate must sit between the dossier and the
        render, so a blocking row fails the build before encoding."""
        source = (Path(__file__).resolve().parents[1] / "core" / "pipeline.py").read_text(
            encoding="utf-8")
        dossier = source.index("visual_report = build_visual_review(")
        gate = source.index("blocked_rows = [row for row in _read_licence_rows(")
        render = source.index('checkpoint.mark("render", "running")', dossier)
        self.assertLess(dossier, gate)
        self.assertLess(gate, render)
        self.assertIn("package_blocks_use(row)", source[gate:render])


    def test_rights_card_paths_are_unique_per_shot(self):
        """Plan-less shots must not share one card file (run32: shared
        rightscard_0_0_*.jpg names became duplicate blocked rows)."""
        from core.pipeline import rights_card_path
        shot_a = {"_media": {"path": "a.mp4"}, "_start": 0.0}
        shot_b = {"_media": {"path": "b.mp4"}, "_start": 4000.0}
        plan = {}
        first = rights_card_path("build", shot_a, plan, 1)
        second = rights_card_path("build", shot_b, plan, 1)
        self.assertNotEqual(first.name, second.name)
        self.assertEqual(first, rights_card_path("build", shot_a, plan, 1))
        self.assertTrue(first.name.startswith("rightscard_0_0_1_"))
        self.assertTrue(first.name.endswith(".jpg"))

    def test_two_blocked_plan_less_shots_resolve_without_a_duplicate_deadlock(self):
        """run32 regression: rights-card swaps for plan-less shots must give
        each shot its own file so the register never re-marks them blocked."""
        import json as _json
        from core.asset_licensing import build_licence_register, package_blocks_use
        from core.pipeline import repair_blocked_rights, rights_card_path
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = []
            for name, start in (("slate.mp4", 0.0), ("presenter.mp4", 5000.0)):
                clip = root / name
                clip.write_bytes(b"video-bytes")
                clips.append(clip)
            timeline = [{"_media": {"type": "video", "path": str(clip)},
                         "_start": start, "narration": "n"}
                        for clip, start in zip(clips, (0.0, 5000.0))]
            self.assertEqual(build_licence_register(timeline, root)["blocked_count"], 2)

            def replace(shot, problem, attempt):
                # Mirrors replace_rights_picture: plan-less, unique card.
                card = rights_card_path(root, shot, {}, attempt)
                card.write_bytes(b"image-bytes-bytes")
                card.with_suffix(card.suffix + ".source.json").write_text(_json.dumps({
                    "provider": "LabLens/AI Studio local graphic renderer",
                    "asset_type": "programmatic_graphic", "ai_generated": False,
                    "font_licence": "SIL Open Font License 1.1 (Noto Sans)",
                    "font_licence_url": "https://openfontlicense.org"}), encoding="utf-8")
                return {"type": "image", "path": str(card), "project_graphic": True}

            records, _report, remaining = repair_blocked_rights(timeline, root, replace)
            self.assertEqual(remaining, [])
            self.assertEqual(len({r["replacement"] for r in records}), 2,
                             "each shot must get its own card file")
            rows = [dict(row) for row in
                    __import__("csv").DictReader((root / "licenses.csv").open(
                        encoding="utf-8-sig"))]
            self.assertFalse([row for row in rows if package_blocks_use(row)])

    def test_visual_review_failure_message_keeps_the_real_cause(self):
        """Annotations, the job row and the rejection diagnostics read str()
        of the wrapper error; run32 saw only the wrapper text."""
        source = (Path(__file__).resolve().parents[1] / "core" / "pipeline.py").read_text(
            encoding="utf-8")
        self.assertIn(
            'f"unreviewable render: {type(exc).__name__}: {exc}"', source)

    def test_rights_replace_uses_unique_cards_and_non_empty_text(self):
        source = (Path(__file__).resolve().parents[1] / "core" / "pipeline.py").read_text(
            encoding="utf-8")
        self.assertIn("card = rights_card_path(bd, shot, plan, attempt)", source)
        self.assertIn('or shot.get("on_screen_text")', source)
        self.assertIn('kicker=plan.get("kicker") or str(script.get("title")', source)



if __name__ == "__main__":
    unittest.main()
