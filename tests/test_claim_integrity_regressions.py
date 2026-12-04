"""Regressions from the live documentary trial and the original editorial gate."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import claim_integrity as ci, claim_repair, script_engine
from core.documentary_editorial_engine import validate_documentary_script
from tests.test_claim_integrity import documentary_script, _orphan


def codes(report):
    return {row["code"] for row in report["issues"] if row["severity"] == "error"}


class TrialReferenceTests(unittest.TestCase):
    def test_source_id_in_claim_refs_is_replaced_only_with_existing_verbatim_claim(self):
        script = documentary_script()
        script["sections"][2]["claim_refs"].remove("C6")
        script["sections"][2]["claim_refs"].append("S6")
        original = copy.deepcopy(script)
        with patch.object(script_engine, "_ask_gemini") as model:
            result = script_engine._repair_claim_integrity(script)
        model.assert_not_called()
        self.assertEqual(script, original)
        self.assertEqual(result["sections"][2]["claim_refs"], ["C5", "C6"])
        self.assertEqual(result["sources"], script["sources"])
        self.assertEqual(result["claims"], ci.normalize_script(script)[0]["claims"])
        audit = result["claim_repair_audit"][-1]
        self.assertEqual((audit["source_id"], audit["claim_id"]), ("S6", "C6"))
        self.assertEqual(audit["verification_status"], "pending_human")
        self.assertTrue(ci.analyze_claim_integrity(result)["passed"])

    def test_ambiguous_source_id_is_not_guessed(self):
        script = documentary_script()
        # A second already-sourced claim occurs verbatim in the same chapter.
        script["claims"][4]["source_ids"] = ["S6"]
        script["sections"][2]["claim_refs"] = ["S6"]
        result, changes = ci.repair_source_references(script)
        self.assertEqual(changes, [])
        self.assertEqual(result["sections"][2]["claim_refs"], ["S6"])
        self.assertIn("section_unknown_claim_ref", codes(ci.analyze_claim_integrity(result)))

    def test_missing_source_or_duplicate_claim_id_never_gets_rewritten(self):
        for problem in ("missing_source", "duplicate_claim"):
            with self.subTest(problem=problem):
                script = documentary_script()
                script["sections"][2]["claim_refs"] = ["C5", "S6"]
                if problem == "missing_source":
                    script["sources"][5]["url"] = ""
                else:
                    script["claims"][0]["claim_id"] = "C6"
                result, changes = ci.repair_source_references(script)
                self.assertEqual(changes, [])
                self.assertIn("S6", result["sections"][2]["claim_refs"])
                self.assertIn("section_unknown_claim_ref", codes(ci.analyze_claim_integrity(result)))

    def test_model_source_correction_needs_existing_link_and_anchor(self):
        script = documentary_script()
        chapter = script["sections"][2]
        chapter["claim_refs"].remove("C6")
        chapter["claim_refs"].append("S6")
        chapter["narration"] = chapter["narration"].replace(
            "Coal production reached 55 million tons in 1951.",
            "Coal output climbed to 55 million tons by 1951.")
        report = ci.analyze_claim_integrity(script)
        item = {"section_index": 2, "invalid_ref": "S6", "claim_id": "C6",
                "narration_anchor": "Coal output climbed to 55 million tons by 1951"}
        repaired, audit = claim_repair.apply_response(script, {"ref_replacements": [item]}, report)
        self.assertEqual(repaired["sources"], script["sources"])
        self.assertEqual(repaired["claims"], ci.normalize_script(script)[0]["claims"])
        self.assertEqual(repaired["sections"][2]["claim_refs"], ["C5", "C6"])
        self.assertEqual(audit[0]["verification_status"], "pending_human")
        self.assertTrue(ci.analyze_claim_integrity(repaired)["passed"])
        for bad in ({"claim_id": "C5"}, {"invalid_ref": "S404"},
                    {"narration_anchor": "A sentence that is not in this chapter"},
                    {"section_index": 99}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                claim_repair.apply_response(script, {"ref_replacements": [{**item, **bad}]}, report)

    def test_existing_claim_can_support_more_than_one_section(self):
        script = documentary_script()
        script["sections"][1]["narration"] += " Coal output climbed to 55 million tons by 1951."
        report = ci.analyze_claim_integrity(script)
        self.assertIn("number_covered_by_unreferenced_claim", codes(report))
        result, audit = claim_repair.apply_response(script, {"mappings": [{
            "claim_id": "C6", "section_index": 1,
            "narration_anchor": "Coal output climbed to 55 million tons by 1951"}]}, report)
        self.assertIn("C6", result["sections"][1]["claim_refs"])
        self.assertIn("C6", result["sections"][2]["claim_refs"])
        self.assertEqual(audit[0]["verification_status"], "pending_human")
        self.assertTrue(ci.analyze_claim_integrity(result)["passed"])

    def test_same_number_alone_is_not_enough_to_map_an_unrelated_claim(self):
        script = _orphan(documentary_script())
        script["sections"][0]["narration"] += " An unrelated survey counted 55 ships during 1951."
        bad = {"claim_id": "C6", "section_index": 0,
               "narration_anchor": "An unrelated survey counted 55 ships during 1951"}
        with self.assertRaises(ValueError):
            claim_repair.apply_response(script, {"mappings": [bad]}, ci.analyze_claim_integrity(script))

    def test_no_partial_changes_if_a_later_proposal_is_invalid(self):
        script = _orphan(documentary_script())
        original = copy.deepcopy(script)
        good = {"claim_id": "C6", "section_index": 2,
                "narration_anchor": "Coal production reached 55 million tons in 1951"}
        with self.assertRaises(ValueError):
            claim_repair.apply_response(script, {"mappings": [good, {**good, "claim_id": "C99"}]},
                                        ci.analyze_claim_integrity(script))
        self.assertEqual(script, original)

    def test_a_malformed_earlier_section_does_not_shift_the_repair_audit_location(self):
        script = _orphan(documentary_script())
        script["sections"].insert(1, None)
        original = copy.deepcopy(script)
        repaired, changes = ci.repair_claim_references(script)
        self.assertEqual(script, original)
        self.assertEqual(changes[0]["claim_id"], "C6")
        self.assertEqual(changes[0]["section_index"], 4)
        self.assertEqual(changes[0]["section_id"], repaired["sections"][3]["section_id"])
        self.assertIn("C6", repaired["sections"][3]["claim_refs"])
        self.assertIn("section_not_object", codes(ci.analyze_claim_integrity(repaired)))

    def test_missing_claim_ref_list_is_not_silently_created_by_mapping_repair(self):
        script = _orphan(documentary_script())
        del script["sections"][2]["claim_refs"]
        repaired, changes = ci.repair_claim_references(script)
        self.assertEqual(changes, [])
        self.assertNotIn("claim_refs", repaired["sections"][2])
        report = ci.analyze_claim_integrity(repaired)
        self.assertIn("section_missing_claim_refs", codes(report))
        self.assertIn("claim_orphaned", codes(report))

    def test_an_anchor_in_a_malformed_and_a_valid_section_remains_ambiguous(self):
        script = _orphan(documentary_script())
        duplicate = copy.deepcopy(script["sections"][2])
        del duplicate["claim_refs"]
        script["sections"].append(duplicate)
        repaired, changes = ci.repair_claim_references(script)
        self.assertEqual(changes, [])
        self.assertNotIn("C6", repaired["sections"][2]["claim_refs"])
        self.assertIn("claim_orphaned", codes(ci.analyze_claim_integrity(repaired)))


class EditorialNonRegressionTests(unittest.TestCase):
    def test_unspoken_annotation_does_not_override_original_orphan_error(self):
        script = _orphan(documentary_script(), keep_sentence=False)
        script["claims"][5].update(status="unspoken", unspoken_reason="Not stated in the narration anywhere.")
        with self.assertRaisesRegex(ValueError, "not mapped to narration via claim_refs: C6"):
            validate_documentary_script(script)

    def test_source_ids_must_remain_a_list_after_normalization(self):
        script = documentary_script()
        script["claims"][0]["source_ids"] = "S1"
        normalized, _ = ci.normalize_script(script)
        self.assertEqual(normalized["claims"][0]["source_ids"], "S1")
        self.assertIn("claim_source_ids_not_list", codes(ci.analyze_claim_integrity(normalized)))
        with self.assertRaisesRegex(ValueError, "source_ids must be a list"):
            validate_documentary_script(normalized)

    def test_short_factual_sentences_and_bare_quantities_are_checked(self):
        script = documentary_script()
        script["sections"][0]["narration"] += " It killed 7 workers. In 1943, factories closed."
        report = ci.analyze_claim_integrity(script)
        unsupported = [row["sentence"] for row in report["issues"]
                       if row["code"] in {"unsupported_numeric_narration",
                                          "number_covered_by_unreferenced_claim"}]
        self.assertTrue(any("7 workers" in s for s in unsupported), unsupported)
        self.assertTrue(any("1943" in s for s in unsupported), unsupported)
        self.assertEqual(ci.factual_numbers("They employed 7 workers."), {"7"})

    def test_a_title_cannot_hide_a_factual_year_elsewhere(self):
        script = documentary_script()
        script["sections"][0]["title"] = "1943"
        script["sections"][0]["narration"] += " In 1943, the factories closed."
        report = ci.analyze_claim_integrity(script)
        self.assertTrue(any(row.get("sentence", "").startswith("In 1943")
                            for row in report["issues"] if row["severity"] == "error"))

    def test_duplicate_section_id_is_a_blocking_error(self):
        script = documentary_script()
        script["sections"][1]["section_id"] = script["sections"][0]["section_id"]
        self.assertIn("section_duplicate_id", codes(ci.analyze_claim_integrity(script)))


class RevisionIdentityTests(unittest.TestCase):
    def test_swapped_ids_resolve_simultaneously_to_original_identity(self):
        old = documentary_script()
        draft = copy.deepcopy(old)
        for claim in draft["claims"]:
            claim["claim_id"] = {"C1": "C2", "C2": "C1"}.get(claim["claim_id"], claim["claim_id"])
        for section in draft["sections"]:
            section["claim_refs"] = [{"C1": "C2", "C2": "C1"}.get(ref, ref)
                                      for ref in section["claim_refs"]]
        reconciled, audit = ci.reconcile_claim_ids(draft, old)
        self.assertEqual([claim["claim_id"] for claim in reconciled["claims"]],
                         [claim["claim_id"] for claim in old["claims"]])
        self.assertEqual(reconciled["sections"][0]["claim_refs"], ["C1", "C2"])
        self.assertEqual(len(audit), 2)
        self.assertTrue(ci.analyze_claim_integrity(reconciled)["passed"])

    def test_saved_revision_preserves_old_script_and_records_changes(self):
        from core import db, projects, script_studio, workspace
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(db, "DB_PATH", Path(directory) / "studio.sqlite"):
            db.init_db()
            project = projects.create_project("Documentary", "Japan", "longform", "english")
            plan = workspace.propose(project, "Explain the recovery.", target_minutes=18)
            workspace.approve(project, plan)
            original = documentary_script()
            original["claim_integrity"] = {"passed": True}
            with patch.object(script_engine, "generate_longform_script", return_value=original):
                workspace.run(project, plan)
            first = script_studio.import_plan(project, plan)
            edited = copy.deepcopy(original)
            edited["claims"][0]["text"] = "Industrial output in 1946 stood at 25 percent of the prewar level."
            second = script_studio.save_revision(project, first, edited)
            saved = script_studio.get_revision(project, second)["script"]
            self.assertEqual(script_studio.get_revision(project, first)["script"], original)
            self.assertEqual(saved["claims"][0]["claim_id"], "C17")
            self.assertEqual(saved["claims"][0]["replaces_claim_id"], "C1")
            self.assertIn("C17", saved["sections"][0]["claim_refs"])
            self.assertNotIn("claim_integrity", saved)
            audit = saved["claim_revision_history"][-1]
            self.assertEqual(audit["base_revision_id"], first)
            self.assertIn("C1", audit["ledger_diff"]["removed"])
            self.assertIn("C17", audit["ledger_diff"]["added"])


if __name__ == "__main__":
    unittest.main()
