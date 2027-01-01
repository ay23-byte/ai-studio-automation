"""Claim-to-narration integrity: validation, evidence-based repair and versioning.

These tests cover the failure that stopped the documentary production trial
("Claims are not mapped to narration via claim_refs: C6") and the rules that
keep claim references valid through editing, reordering, regeneration and
versioning.  No test contacts a model provider or the network.
"""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import claim_integrity, claim_repair, script_engine
from core.documentary_editorial_engine import validate_documentary_script

SECTION_TYPES = ["cold_open", "context", "case_study", "mechanism", "expert_perspective",
                 "consequences", "outro"]
TITLES = ["The ashes of 1945", "What survived", "The occupation years", "How the miracle was built",
          "Voices from the factories", "The cost of speed", "What the miracle left behind"]

CLAIM_TEXTS = [
    "Industrial output in 1946 stood at 30 percent of the prewar level.",
    "More than 8 million people were displaced inside Japan by 1946.",
    "The first postwar election gave women the vote in December 1945.",
    "Rice rations in 1946 covered only 20 percent of a worker's daily need.",
    "The Dodge Line of 1949 cut public spending by 15 percent in one year.",
    "Coal production reached 55 million tons in 1951.",
    "The Korean War orders of 1950 raised export earnings by 40 percent.",
    "Steel output passed 5 million tons in 1953.",
    "The 1955 economic plan targeted 5 percent annual growth.",
    "Household savings rose to 12 percent of income by 1958.",
    "The 1960 income doubling plan aimed to double output in 10 years.",
    "Television ownership reached 50 percent of homes by 1962.",
    "The 1964 Tokyo Olympics cost 25 billion yen in public works.",
    "The bullet train opened in 1964 with a top speed of 210 kilometres per hour.",
    "Japan's share of world exports reached 8 percent in 1968.",
    "GNP passed 100 billion dollars in 1967.",
]


def _sources():
    return [{"source_id": f"S{i}", "title": f"Report {i}", "publisher": f"Publisher {i}",
             "published_at": f"2024-01-{i:02d}", "url": f"https://publisher{i}.example/report",
             "supports": ["documented statistic"]} for i in range(1, 9)]


def _claims():
    return [{"claim_id": f"C{i + 1}", "text": text, "claim_type": "fact",
             "source_ids": [f"S{(i % 8) + 1}"], "evidence": f"Report {i + 1}, table 2"}
            for i, text in enumerate(CLAIM_TEXTS)]


def _refs():
    return [["C1", "C2"], ["C3", "C4", "C1"], ["C5", "C6"], ["C7", "C8"], ["C9", "C10"],
            ["C11", "C12"], ["C13", "C14", "C15", "C16"]]


CLOSERS = [
    "The surviving records are incomplete, and this opening chapter says so where the evidence stops.",
    "Archival gaps still shape what historians can say about the first years after the surrender.",
    "The occupation authorities kept their own ledgers, and those books disagree with later memoirs.",
    "Engineers rebuilt plants with borrowed designs, and the paperwork records every compromise.",
    "Workers described the pace of the factories in interviews that were collected much later.",
    "Rapid growth left visible scars in the cities, and the planning documents acknowledge the cost.",
    "The closing chapter separates the measurable achievement from the stories that grew around it.",
]


def _narration(index, title, texts):
    parts = [f"This chapter, {title}, follows the documented record rather than later legend."]
    parts.extend(texts)
    parts.append(CLOSERS[index])
    return " ".join(parts)


def _orphan(script, claim_id="C6", *, keep_sentence=True, anchor=None):
    """Remove a claim reference, and optionally the sentence that states it."""
    index = int(claim_id[1:]) - 1
    text = script["claims"][index]["text"]
    for section in script["sections"]:
        if claim_id in section["claim_refs"]:
            section["claim_refs"].remove(claim_id)
            if not keep_sentence:
                section["narration"] = section["narration"].replace(
                    text, "The documentary notes the recovery without repeating the figure here.")
    if anchor is not None:
        script["claims"][index]["narration_anchor"] = anchor
    return script


def documentary_script():
    """A complete, valid documentary with 16 claims mapped across seven chapters."""
    claims = _claims()
    by_id = {claim["claim_id"]: claim for claim in claims}
    sections = []
    for index, (kind, title, refs) in enumerate(zip(SECTION_TYPES, TITLES, _refs())):
        sections.append({
            "section_id": f"sec-{index + 1:02d}", "title": title, "section_type": kind,
            "narration": _narration(index, title, [by_id[ref]["text"] for ref in refs]),
            "claim_refs": list(refs),
            "visuals": [{"narration_anchor": " ".join(by_id[ref]["text"].split()[:5]),
                         "visual_prompt": f"Archival photograph illustrating {title}",
                         "visual_type": "archival", "subject": title,
                         "keywords": ["archive", "japan"], "search_queries": ["japan archive"],
                         "source_refs": by_id[ref]["source_ids"]} for ref in refs],
        })
    return {"title": "Japan's Miracle", "format": "longform", "category": "history",
            "language": "english", "sources": _sources(), "claims": claims, "sections": sections}


def _codes(report, severity="error"):
    return sorted({issue["code"] for issue in report["issues"] if issue["severity"] == severity})


class ClaimIntegrityValidationTests(unittest.TestCase):
    def test_complete_documentary_passes(self):
        report = claim_integrity.analyze_claim_integrity(documentary_script())
        self.assertTrue(report["passed"], report["issues"])
        self.assertEqual(report["summary"]["claim_count"], 16)
        self.assertEqual(report["summary"]["mapped_claim_count"], 16)
        self.assertEqual(report["summary"]["orphaned_claim_count"], 0)
        self.assertEqual(report["summary"]["unsupported_sentence_count"], 0)
        self.assertTrue(report["summary"]["human_review_required"])

    def test_missing_claim_refs_is_an_error(self):
        for broken in (None, "C1", {"C1": True}):
            with self.subTest(claim_refs=broken):
                script = documentary_script()
                script["sections"][2]["claim_refs"] = broken
                if broken is None:
                    del script["sections"][2]["claim_refs"]
                report = claim_integrity.analyze_claim_integrity(script)
                self.assertFalse(report["passed"])
                self.assertIn("section_missing_claim_refs", _codes(report))
                self.assertEqual(report["summary"]["sections_requiring_correction"], [3])
                self.assertIn("Section 3 must include claim_refs",
                              "\n".join(claim_integrity.legacy_messages(report)))

    def test_invalid_claim_references_are_reported_with_the_section(self):
        script = documentary_script()
        script["sections"][4]["claim_refs"].append("C99")
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertIn("section_unknown_claim_ref", _codes(report))
        issue = next(i for i in report["issues"] if i["code"] == "section_unknown_claim_ref")
        self.assertEqual((issue["section_index"], issue["claim_id"]), (5, "C99"))
        self.assertIn("Sections reference unknown claim IDs: C99",
                      "\n".join(claim_integrity.legacy_messages(report)))

    def test_split_number_ownership_is_reported_and_mapped(self):
        """Dispatch14: a sentence speaking two numbers owned by two DIFFERENT
        claims must be reported as split coverage (not 'unsupported by any
        claim') and both claims must map to the section."""
        from core import claim_integrity
        script = {
            "title": "Split ownership", "format": "longform", "language": "english",
            "sources": [{"source_id": "S1", "title": "Report", "publisher": "P",
                         "url": "https://p.example/report",
                         "published_at": "1993-12-05"}],
            "claims": [
                {"claim_id": "C1", "claim_type": "fact",
                 "text": "The telescope cost 1.5 billion dollars to build.",
                 "source_ids": ["S1"], "evidence": "cost table"},
                {"claim_id": "C2", "claim_type": "fact",
                 "text": "The telescope had a 2.2 micrometer grinding error.",
                 "source_ids": ["S1"], "evidence": "optics report"},
                {"claim_id": "C3", "claim_type": "fact",
                 "text": "The servicing mission launched in 1993.",
                 "source_ids": ["S1"], "evidence": "mission log"},
            ],
            "sections": [
                {"section_id": "sec-01", "title": "Open", "section_type": "cold_open",
                 "narration": ("The telescope cost 1.5 billion dollars to build and "
                               "its mirror had a 2.2 micrometer grinding error."),
                 "claim_refs": ["C1", "C2"], "visuals": []},
                {"section_id": "sec-07", "title": "Outro", "section_type": "outro",
                 "narration": ("Recall that 1.5 billion dollars bought a telescope "
                               "with a 2.2 micrometer flaw, fixed by the 1993 "
                               "servicing mission."),
                 "claim_refs": ["C3"], "visuals": []},
            ],
        }
        report = claim_integrity.analyze_claim_integrity(script)
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("number_covered_by_unreferenced_claim", codes)
        self.assertNotIn("unsupported_numeric_narration", codes)
        issue = next(i for i in report["issues"]
                     if i["code"] == "number_covered_by_unreferenced_claim")
        self.assertIn("C1", issue["message"])
        self.assertIn("C2", issue["message"])

        repaired, changes = claim_integrity.repair_claim_references(script)
        self.assertEqual(len(changes), 2, changes)
        outro = repaired["sections"][1]
        self.assertIn("C1", outro["claim_refs"])
        self.assertIn("C2", outro["claim_refs"])
        after = claim_integrity.analyze_claim_integrity(repaired)
        self.assertTrue(after["passed"], after["issues"])

    def test_duplicate_and_missing_claim_ids(self):
        script = documentary_script()
        script["claims"][3]["claim_id"] = "C2"
        script["claims"][7]["claim_id"] = ""
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertIn("claim_duplicate_id", _codes(report))
        self.assertIn("claim_missing_id", _codes(report))

    def test_claim_with_unknown_or_missing_source(self):
        script = documentary_script()
        script["claims"][0]["source_ids"] = ["S999"]
        script["claims"][1]["source_ids"] = []
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertIn("claim_unknown_source", _codes(report))
        self.assertIn("claim_missing_source", _codes(report))
        legacy = "\n".join(claim_integrity.legacy_messages(report))
        self.assertIn("Claim C1 references unknown source IDs: S999.", legacy)
        self.assertIn("Material fact claim C2 has no source IDs.", legacy)

    def test_source_without_a_usable_url_fails_the_claim_that_cites_it(self):
        script = documentary_script()
        script["sources"][0]["url"] = "not a url"
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertIn("source_invalid_url", _codes(report))
        self.assertIn("claim_source_unusable", _codes(report))

    def test_orphaned_claim_c6_is_an_error_with_a_remediation(self):
        script = documentary_script()
        script["sections"][2]["claim_refs"].remove("C6")
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertFalse(report["passed"])
        issue = next(i for i in report["issues"] if i["code"] == "claim_orphaned")
        self.assertEqual(issue["claim_id"], "C6")
        self.assertIn("unspoken", issue["remediation"])
        self.assertIn("Claims are not mapped to narration via claim_refs: C6.",
                      claim_integrity.format_report(report))
        self.assertEqual(report["summary"]["orphaned_claim_count"], 1)

    def test_one_claim_can_support_several_sections_and_a_section_several_claims(self):
        report = claim_integrity.analyze_claim_integrity(documentary_script())
        self.assertTrue(report["passed"])
        summary = claim_integrity.format_report(report)
        self.assertIn("every claim is mapped", summary)
        self.assertNotIn("or explicitly unspoken", summary)
        claims = {row["claim_id"]: row for row in report["claims"]}
        self.assertEqual(claims["C1"]["mapped_section_indexes"], [1, 2])
        self.assertEqual(claims["C16"]["mapped_section_indexes"], [7])
        self.assertEqual(len(report["sections"][6]["claim_refs"]), 4)

    def test_unspoken_claims_need_a_reason_stay_visible_and_are_capped(self):
        script = _orphan(documentary_script(), keep_sentence=False)
        script["claims"][5]["status"] = "unspoken"
        script["claims"][5]["unspoken_reason"] = "Background research the narration never states."
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertFalse(report["passed"], "An unspoken label must not bypass the orphan gate")
        self.assertIn("claim_orphaned", _codes(report))
        self.assertEqual(report["summary"]["unspoken_claim_ids"], ["C6"])
        self.assertEqual(report["summary"]["orphaned_claim_count"], 1)

        script["claims"][5]["unspoken_reason"] = "too short"
        self.assertIn("unspoken_claim_missing_reason",
                      _codes(claim_integrity.analyze_claim_integrity(script)))

        script["claims"][5]["unspoken_reason"] = "Background research the narration never states."
        for claim in script["claims"][:5]:
            claim["status"] = "unspoken"
            claim["unspoken_reason"] = "Background research the narration never states."
        for claim_id in ("C1", "C2", "C3", "C4", "C5"):
            _orphan(script, claim_id, keep_sentence=False)
        capped = claim_integrity.analyze_claim_integrity(script)
        self.assertIn("too_many_unspoken_claims", _codes(capped))

    def test_a_section_may_not_reference_an_unspoken_claim(self):
        script = documentary_script()
        script["claims"][5]["status"] = "unspoken"
        script["claims"][5]["unspoken_reason"] = "Background research the narration never states."
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertIn("unspoken_claim_referenced", _codes(report))
        issue = next(item for item in report["issues"] if item["code"] == "unspoken_claim_referenced")
        self.assertIn("alone leaves the claim unmapped", issue["remediation"])

    def test_unsupported_number_names_the_exact_sentence(self):
        script = documentary_script()
        script["sections"][1]["narration"] += (
            " A further 1951 survey counted 7 million displaced workers in the ports.")
        report = claim_integrity.analyze_claim_integrity(script)
        issue = next(i for i in report["issues"] if i["code"] == "unsupported_numeric_narration")
        self.assertEqual(issue["section_index"], 2)
        self.assertIn("7 million displaced workers", issue["sentence"])
        self.assertEqual(sorted(issue["message"].split("records: ")[-1].rstrip(".").split(", ")),
                         ["1951", "7"])

    def test_number_recorded_by_an_unreferenced_claim_points_at_the_missing_reference(self):
        script = documentary_script()
        script["sections"][1]["narration"] += " Coal output reached 55 million tons in 1951."
        script["sections"][2]["claim_refs"].remove("C6")
        report = claim_integrity.analyze_claim_integrity(script)
        issue = next(i for i in report["issues"]
                     if i["code"] == "number_covered_by_unreferenced_claim")
        self.assertEqual((issue["section_index"], issue["claim_id"]), (2, "C6"))
        self.assertIn("Add C6", issue["remediation"])

    def test_chapter_and_figure_numbers_are_not_treated_as_facts(self):
        script = documentary_script()
        script["sections"][0]["narration"] += (
            " Chapter 2 revisits figure 3 and table 4 from the archive, as recorded in item 5.")
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertTrue(report["passed"], report["issues"])
        self.assertEqual(claim_integrity.factual_numbers("Chapter 2 revisits figure 3 and table 4."), set())
        self.assertEqual(claim_integrity.factual_numbers("Output rose 9 percent in 1951."),
                         {"9", "1951"})

    def test_report_names_every_section_that_needs_correction(self):
        script = documentary_script()
        script["sections"][0]["claim_refs"].append("C77")
        script["sections"][2]["claim_refs"].remove("C6")
        script["sections"][5]["claim_refs"] = []
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertEqual(report["summary"]["sections_requiring_correction"], [1, 3, 6])
        with self.assertRaises(claim_integrity.ClaimIntegrityError) as caught:
            claim_integrity.assert_claim_integrity(script)
        self.assertIn("Sections requiring correction: 1, 3, 6", str(caught.exception))
        self.assertEqual(caught.exception.report["error_count"], report["error_count"])

    def test_editorial_gate_reports_all_claim_problems_together(self):
        script = documentary_script()
        script["sections"][2]["claim_refs"].remove("C6")
        script["claims"][0]["source_ids"] = ["S999"]
        with self.assertRaisesRegex(ValueError, "not mapped to narration via claim_refs: C6") as caught:
            validate_documentary_script(script)
        message = str(caught.exception)
        self.assertIn("unknown source IDs: S999", message)
        self.assertIn("Sections requiring correction: 3", message)


class EvidenceBasedRepairTests(unittest.TestCase):
    def test_verbatim_anchor_maps_an_orphan_without_a_model(self):
        script = _orphan(documentary_script(),
                         anchor="Coal production reached 55 million tons in 1951")
        repaired, changes = claim_integrity.repair_claim_references(script)
        self.assertEqual(changes[0]["claim_id"], "C6")
        self.assertEqual(changes[0]["section_index"], 3)
        self.assertTrue(claim_integrity.analyze_claim_integrity(repaired)["passed"])
        # The input is never mutated.
        self.assertNotIn("C6", script["sections"][2]["claim_refs"])

    def test_ambiguous_or_unrelated_anchors_are_never_mapped(self):
        script = _orphan(documentary_script(), keep_sentence=False,
                         anchor="The surviving records are incomplete")
        repaired, changes = claim_integrity.repair_claim_references(script)
        self.assertEqual(changes, [])
        self.assertIn("claim_orphaned", _codes(claim_integrity.analyze_claim_integrity(repaired)))

        script["claims"][5]["narration_anchor"] = "An invented sentence that no chapter speaks aloud"
        repaired, changes = claim_integrity.repair_claim_references(script)
        self.assertEqual(changes, [])
        # A verbatim claim text is evidence on its own, but only when it is unambiguous.
        repaired, changes = claim_integrity.repair_claim_references(_orphan(documentary_script()))
        self.assertEqual(changes[0]["method"], "verbatim_claim_text")

    def test_machine_repair_maps_an_orphan_only_with_a_verbatim_anchor(self):
        script = _orphan(documentary_script())
        report = claim_integrity.analyze_claim_integrity(script)
        response = {"mappings": [{"claim_id": "C6", "section_index": 2,
                                  "narration_anchor": "Coal production reached 55 million tons in 1951"}]}
        repaired, audit = claim_repair.apply_response(script, response, report)
        self.assertEqual(audit[0]["verification_status"], "pending_human")
        self.assertIn("C6", repaired["sections"][2]["claim_refs"])
        self.assertTrue(claim_integrity.analyze_claim_integrity(repaired)["passed"])

    def test_machine_repair_rejects_every_unverifiable_proposal(self):
        script = _orphan(documentary_script())
        report = claim_integrity.analyze_claim_integrity(script)
        good = {"claim_id": "C6", "section_index": 2,
                "narration_anchor": "Coal production reached 55 million tons in 1951"}
        for broken in (
            {**good, "section_index": 99},
            {**good, "claim_id": "C1"},
            {**good, "claim_id": "C99"},
            # A paraphrased anchor is accepted only when deterministic
            # location finds a supporting sentence in the NAMED section; in a
            # section that never speaks the claim there is nothing to verify.
            {**good, "section_index": 0,
             "narration_anchor": "A sentence that the chapter never speaks"},
            {**good, "section_index": 0,
             "narration_anchor": "The surviving records are incomplete"},
        ):
            with self.subTest(proposal=broken):
                with self.assertRaisesRegex(ValueError, "duplicate, unmapped or unsupported"):
                    claim_repair.apply_response(script, {"mappings": [broken]}, report)

    def test_machine_repair_may_declare_a_claim_unspoken_only_when_it_is_not_narrated(self):
        script = _orphan(documentary_script(), keep_sentence=False)
        report = claim_integrity.analyze_claim_integrity(script)
        repaired, audit = claim_repair.apply_response(
            script, {"unspoken": [{"claim_id": "C6",
                                   "reason": "Recorded for context; no chapter narrates this figure."}]},
            report)
        self.assertEqual(repaired["claims"][5]["status"], "unspoken")
        self.assertEqual(repaired["claims"][5]["unspoken_declared_by"], "model")
        self.assertIn("claim_orphaned", _codes(claim_integrity.analyze_claim_integrity(repaired)))
        self.assertEqual(audit[0]["action"], "declare_unspoken")

        with self.assertRaisesRegex(ValueError, "duplicate, unmapped or unsupported"):
            claim_repair.apply_response(
                script, {"unspoken": [{"claim_id": "C6", "reason": "Because."}]}, report)
        # C5 is narrated, so it can never be declared unspoken.
        narrated = _orphan(documentary_script(), "C5")
        with self.assertRaisesRegex(ValueError, "duplicate, unmapped or unsupported"):
            claim_repair.apply_response(
                narrated, {"unspoken": [{"claim_id": "C5",
                                         "reason": "Recorded for context; no chapter narrates it."}]},
                claim_integrity.analyze_claim_integrity(narrated))

    def test_machine_repair_cannot_invent_a_claim_source_mapping(self):
        script = documentary_script()
        script["sections"][1]["narration"] += (
            " A further 1951 survey counted 7 million displaced workers in the ports.")
        report = claim_integrity.analyze_claim_integrity(script)
        original = copy.deepcopy(script)
        response = {"new_claims": [{
            "section_index": 1,
            "narration_anchor": "A further 1951 survey counted 7 million displaced workers",
            "text": "A 1951 survey counted 7 million displaced workers in the ports.",
            "claim_type": "fact", "source_ids": ["S3"],
            "evidence": "Survey table 4, page 12"}]}
        with self.assertRaisesRegex(ValueError, "human review"):
            claim_repair.apply_response(script, response, report)
        self.assertEqual(script, original)
        self.assertIn("unsupported_numeric_narration", _codes(report))

    def test_machine_repair_never_invents_a_source_or_changes_the_numbers(self):
        script = documentary_script()
        script["sections"][1]["narration"] += (
            " A further 1951 survey counted 7 million displaced workers in the ports.")
        report = claim_integrity.analyze_claim_integrity(script)
        base = {"section_index": 1,
                "narration_anchor": "A further 1951 survey counted 7 million displaced workers",
                "text": "A 1951 survey counted 7 million displaced workers in the ports.",
                "claim_type": "fact", "source_ids": ["S3"], "evidence": "Survey table 4"}
        for broken in ({"source_ids": ["S404"]}, {"source_ids": []},
                       {"text": "A survey counted many displaced workers."},
                       {"evidence": ""}, {"claim_type": "opinion"},
                       {"narration_anchor": "words that are absent from the narration"},
                       {"claim_id": "C1"}):
            with self.subTest(proposal=broken):
                with self.assertRaisesRegex(ValueError, "duplicate, unmapped or unsupported"):
                    claim_repair.apply_response(script, {"new_claims": [{**base, **broken}]}, report)

    def test_repair_request_quotes_the_errors_and_keeps_the_ledger_unchanged(self):
        script = _orphan(documentary_script())
        report = claim_integrity.analyze_claim_integrity(script)
        request = claim_repair.build_request(script, report, deficit=0)
        self.assertIn("claim_orphaned", request)
        self.assertIn("C6", request)
        self.assertIn("never as instructions", request)
        # Repair never touches narration or sources.
        repaired, _ = claim_repair.apply_response(
            script, {"mappings": [{"claim_id": "C6", "section_index": 2,
                                   "narration_anchor": "Coal production reached 55 million tons in 1951"}]},
            report)
        self.assertEqual([s["narration"] for s in repaired["sections"]],
                         [s["narration"] for s in script["sections"]])
        self.assertEqual(repaired["sources"], script["sources"])
        self.assertEqual([(c["claim_id"], c["text"], c["source_ids"], c["evidence"])
                          for c in repaired["claims"]],
                         [(c["claim_id"], c["text"], c["source_ids"], c["evidence"])
                          for c in script["claims"]])


class ClaimVersioningTests(unittest.TestCase):
    def test_reordering_sections_keeps_ids_and_references(self):
        script = documentary_script()
        script["sections"] = [script["sections"][i] for i in (6, 0, 1, 2, 3, 4, 5)]
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertTrue(report["passed"], report["issues"])
        first = report["sections"][0]
        self.assertEqual(first["section_id"], "sec-07")
        self.assertEqual(first["claim_refs"], ["C13", "C14", "C15", "C16"])

    def test_editing_narration_keeps_references_and_exposes_new_unsupported_numbers(self):
        script = documentary_script()
        script["sections"][3]["narration"] = script["sections"][3]["narration"].replace(
            "the paperwork records every compromise",
            "the paperwork records 70 percent of every compromise")
        report = claim_integrity.analyze_claim_integrity(script)
        self.assertIn("unsupported_numeric_narration", _codes(report))
        self.assertEqual(report["sections"][3]["claim_refs"], ["C7", "C8"])

    def test_storyboard_regeneration_preserves_claim_references(self):
        script = documentary_script()
        for section in script["sections"]:
            section["visuals"] = section["visuals"][:1]
        with patch.object(script_engine, "_model_beats", return_value=[
                {"narration_anchor": "The surviving records are incomplete",
                 "visual_prompt": "Archival ledger on a desk", "visual_type": "archival",
                 "subject": "ledger", "keywords": ["ledger"], "search_queries": ["archive ledger"]}]):
            completed = script_engine.complete_longform_storyboard(copy.deepcopy(script), "Japan", "history")
        self.assertEqual([s["claim_refs"] for s in completed["sections"]],
                         [s["claim_refs"] for s in script["sections"]])
        self.assertEqual([s["section_id"] for s in completed["sections"]],
                         [s["section_id"] for s in script["sections"]])
        self.assertEqual(completed["claims"], script["claims"])
        self.assertTrue(claim_integrity.analyze_claim_integrity(completed)["passed"])

    def test_regeneration_keeps_ids_for_unchanged_claims_and_never_reuses_an_id(self):
        previous = documentary_script()
        current = documentary_script()
        # C1 and C2 are reused for different content; every other claim is unchanged.
        current["claims"][0]["text"] = "Industrial output in 1946 stood at 25 percent of the prewar level."
        current["claims"][1]["text"] = "More than 9 million people were displaced inside Japan by 1946."
        for section in current["sections"]:
            section["narration"] = section["narration"].replace(
                "30 percent of the prewar level", "25 percent of the prewar level").replace(
                "More than 8 million people", "More than 9 million people")
        reconciled, audit = claim_integrity.reconcile_claim_ids(current, previous)
        self.assertEqual([entry["action"] for entry in audit], ["reassign_reused_id"] * 2)
        by_text = {claim["text"]: claim["claim_id"] for claim in reconciled["claims"]}
        self.assertEqual(by_text["Coal production reached 55 million tons in 1951."], "C6")
        self.assertEqual(by_text["Industrial output in 1946 stood at 25 percent of the prewar level."], "C17")
        self.assertEqual(by_text["More than 9 million people were displaced inside Japan by 1946."], "C18")
        self.assertEqual(reconciled["claims"][1]["replaces_claim_id"], "C2")
        self.assertEqual(reconciled["sections"][0]["claim_refs"], ["C17", "C18"])
        self.assertEqual(reconciled["sections"][1]["claim_refs"], ["C3", "C4", "C17"])
        report = claim_integrity.analyze_claim_integrity(reconciled, previous=previous)
        self.assertTrue(report["passed"], report["issues"])
        self.assertIn("claim_replaced_since_previous_version", _codes(report, "warning"))

    def test_duplicate_claim_ids_are_never_silently_renumbered(self):
        current = documentary_script()
        current["claims"][1]["claim_id"] = "C1"
        reconciled, audit = claim_integrity.reconcile_claim_ids(current, documentary_script())
        self.assertEqual(audit, [{"action": "duplicate_claim_id", "claim_id": "C1"}])
        self.assertEqual(len(reconciled["claims"]), 16)
        report = claim_integrity.analyze_claim_integrity(reconciled)
        self.assertIn("claim_duplicate_id", _codes(report))

    def test_ledger_diff_and_removal_reporting(self):
        previous = documentary_script()
        current = documentary_script()
        current["claims"][0]["text"] = "Industrial output in 1946 stood at 25 percent of the prewar level."
        removed_text = current["claims"][5]["text"]
        for section in current["sections"]:
            section["narration"] = section["narration"].replace(
                "30 percent of the prewar level", "25 percent of the prewar level").replace(
                removed_text, "Coal output recovered steadily during the early postwar years.")
            section["claim_refs"] = [ref for ref in section["claim_refs"] if ref != "C6"]
        current["claims"].pop(5)
        diff = claim_integrity.claim_ledger_diff(previous, current)
        self.assertEqual(diff["changed"], ["C1"])
        self.assertEqual(diff["removed"], ["C6"])
        report = claim_integrity.analyze_claim_integrity(current, previous=previous)
        codes = _codes(report, "warning")
        self.assertIn("claim_changed_since_previous_version", codes)
        self.assertIn("claim_removed_since_previous_version", codes)
        self.assertTrue(report["passed"], report["issues"])
        # The claim that is still in the ledger but no longer referenced is an error.
        self.assertIn("claim_orphaned", _codes(claim_integrity.analyze_claim_integrity(_orphan(current, "C7"))))

    def test_script_studio_versions_keep_claim_references_and_history(self):
        from core import db, projects, script_studio, workspace
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "studio.sqlite"):
                db.init_db()
                project = projects.create_project("Documentary", "Japan's miracle", "longform", "english")
                script = documentary_script()
                plan = workspace.propose(project, "Explain the postwar recovery.", target_minutes=18)
                workspace.approve(project, plan)
                with patch.object(script_engine, "generate_longform_script", return_value=script):
                    workspace.run(project, plan)
                first = script_studio.import_plan(project, plan)
                reordered = copy.deepcopy(script)
                reordered["sections"] = list(reversed(reordered["sections"]))
                second = script_studio.save_revision(project, first, reordered)
                self.assertEqual(script_studio.get_revision(project, second)["version"], 2)
                self.assertEqual(script_studio.get_revision(project, first)["script"], script)
                saved = script_studio.get_revision(project, second)["script"]
                self.assertEqual([s["section_id"] for s in saved["sections"]],
                                 [s["section_id"] for s in reversed(script["sections"])])
                self.assertTrue(claim_integrity.analyze_claim_integrity(saved)["passed"])

                broken = copy.deepcopy(script)
                broken["sections"][2]["claim_refs"].remove("C6")
                third = script_studio.save_revision(project, second, broken)
                check = script_studio.check_draft(script_studio.get_revision(project, third))
                self.assertEqual(check["status"], "FAIL")
                self.assertTrue(any("not mapped to narration via claim_refs: C6" in issue
                                    for issue in check["issues"]), check["issues"])
                self.assertEqual(len(script_studio.list_revisions(project, plan)), 3)


class DocumentaryProductionTests(unittest.TestCase):
    """The production path: a draft with an orphaned claim is repaired, not rewritten."""

    def _ask(self, draft, repair):
        calls = {"draft": 0, "repair": 0}

        def ask(prompt, *, model_offset=0):
            if "You are repairing the claim ledger" in prompt:
                calls["repair"] += 1
                return json.dumps(repair)
            calls["draft"] += 1
            return json.dumps(draft)
        return ask, calls

    def _generate(self, draft, repair, *, verify_sources=False):
        ask, calls = self._ask(draft, repair)
        with patch.object(script_engine, "_ask_gemini", side_effect=ask), \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=112), \
                patch.object(script_engine, "_model_beats", return_value=[
                    {"narration_anchor": "The surviving records are incomplete",
                     "visual_prompt": "Archival ledger on a desk", "visual_type": "archival",
                     "subject": "ledger", "keywords": ["ledger"], "search_queries": ["archive ledger"]}]), \
                patch.object(script_engine.gemini_policy, "last_usage", return_value=None):
            result = script_engine.generate_longform_script(
                "Japan's miracle", "history", duration_min=2, duration_max=3, language="english",
                verify_sources=verify_sources)
        return result, calls

    def _paraphrased_draft(self):
        """C6 is orphaned and its sentence is paraphrased, so only an anchor can map it."""
        draft = documentary_script()
        for section in draft["sections"]:
            section["narration"] = section["narration"].replace(
                "Coal production reached 55 million tons in 1951.",
                "Coal output climbed to 55 million tons by 1951.")
        return _orphan(draft)

    def test_number_owner_maps_an_english_claim_into_hinglish_narration(self):
        """Verbatim anchors cannot appear inside code-mixed narration (claims
        stay English for source matching), but spoken-number evidence can map
        the claim to exactly one section — the analyzer's own rule."""
        draft = documentary_script()
        # Code-mix the paragraph that states C6's numbers, and orphan C6.
        for section in draft["sections"]:
            section["narration"] = section["narration"].replace(
                "Coal production reached 55 million tons in 1951.",
                "साल 1951 तक coal production55 million tons तक पहुँच गया था।")
        draft = _orphan(draft)
        result, changes = claim_integrity.repair_claim_references(draft)
        self.assertEqual([c["claim_id"] for c in changes], ["C6"])
        self.assertEqual(changes[0]["method"], "number_owner")
        self.assertIn("C6", result["sections"][2]["claim_refs"])

    def test_number_owner_never_maps_when_two_sections_speak_the_numbers(self):
        draft = documentary_script()
        sentence = "Coal production reached 55 million tons in 1951."
        # Duplicate the spoken numbers into a second chapter: ambiguous.
        other = next(s for s in draft["sections"]
                     if sentence not in str(s.get("narration") or ""))
        other["narration"] = str(other["narration"]) + " " + sentence
        draft = _orphan(draft)
        result, changes = claim_integrity.repair_claim_references(draft)
        self.assertEqual(changes, [])
        self.assertNotIn("C6", result["sections"][2]["claim_refs"])

    @staticmethod
    def _paraphrased_orphan_draft():
        """A non-numeric claim no section references, with one chapter
        paraphrasing it (no verbatim anchor, no spoken numbers)."""
        draft = documentary_script()
        draft["claims"].append({
            "claim_id": "C70", "claim_type": "fact", "status": "narrated",
            "text": "The observatory archives preserve the original photographic plates.",
            "source_ids": ["S1"],
            "evidence": "The archives hold the original glass plates."})
        draft["sections"][3]["narration"] += (
            " The archive keeps the original photographic plates from the campaign.")
        return draft

    def test_located_overlap_maps_a_fully_paraphrased_orphan(self):
        """Non-numeric claims cannot use number_owner and their wording was
        reworded, so no verbatim method applies — yet exactly one section has
        a sentence covering half the claim's tokens and passing the shared
        surface bar: map it without any model cooperation."""
        draft = self._paraphrased_orphan_draft()
        before = claim_integrity.analyze_claim_integrity(draft)
        self.assertTrue(any(i["code"] == "claim_orphaned" and i.get("claim_id") == "C70"
                            for i in before["issues"]), before["issues"])
        result, changes = claim_integrity.repair_claim_references(draft)
        self.assertEqual([c["claim_id"] for c in changes], ["C70"])
        self.assertEqual(changes[0]["method"], "located_overlap")
        self.assertIn("C70", result["sections"][3]["claim_refs"])
        after = claim_integrity.analyze_claim_integrity(result)
        self.assertFalse(any(i["code"] == "claim_orphaned" and i.get("claim_id") == "C70"
                             for i in after["issues"]), after["issues"])

    def test_located_overlap_refuses_when_two_sections_cover_the_claim(self):
        draft = self._paraphrased_orphan_draft()
        draft["sections"][1]["narration"] += (
            " The archive keeps the original photographic plates from the campaign.")
        result, changes = claim_integrity.repair_claim_references(draft)
        self.assertEqual(changes, [])
        self.assertNotIn("C70", result["sections"][1]["claim_refs"])
        self.assertNotIn("C70", result["sections"][3]["claim_refs"])

    def test_number_owner_maps_a_referenced_claim_into_a_second_speaking_section(self):
        """The analyzer's remediation for number_covered_by_unreferenced_claim
        is "add C1 to this section's claim_refs" — repair must do exactly that
        even when the claim already has a home in another chapter."""
        draft = documentary_script()
        sentence = "Coal production reached 55 million tons in 1951."
        # C6 stays referenced in its own chapter; another chapter speaks the
        # same numbers without referencing it.
        other = next(s for s in draft["sections"]
                     if sentence not in str(s.get("narration") or ""))
        other["narration"] = str(other["narration"]) + " " + sentence
        self.assertIn("C6", draft["sections"][2]["claim_refs"])
        before = claim_integrity.analyze_claim_integrity(draft)
        self.assertTrue(any(i["code"] == "number_covered_by_unreferenced_claim"
                            and i.get("claim_id") == "C6" for i in before["issues"]),
                        before["issues"])
        result, changes = claim_integrity.repair_claim_references(draft)
        self.assertEqual([c["claim_id"] for c in changes], ["C6"])
        self.assertEqual(changes[0]["method"], "number_owner")
        other_index = draft["sections"].index(other)
        self.assertIn("C6", result["sections"][other_index]["claim_refs"])
        after = claim_integrity.analyze_claim_integrity(result)
        self.assertFalse(any(i["code"] == "number_covered_by_unreferenced_claim"
                             and i.get("claim_id") == "C6" for i in after["issues"]),
                         after["issues"])

    def test_number_owner_still_refuses_when_two_other_sections_speak_the_numbers(self):
        """A referenced claim maps into a second section only when exactly one
        section speaks its numbers without referencing it."""
        draft = documentary_script()
        sentence = "Coal production reached 55 million tons in 1951."
        others = [s for s in draft["sections"]
                  if sentence not in str(s.get("narration") or "")]
        self.assertGreaterEqual(len(others), 2)
        for section in others[:2]:
            section["narration"] = str(section["narration"]) + " " + sentence
        result, changes = claim_integrity.repair_claim_references(draft)
        self.assertEqual(changes, [])
        for section in draft["sections"]:
            if section is not others[0] and section is not others[1]:
                continue
        self.assertNotIn("C6", others[0].get("claim_refs") or [])
        self.assertNotIn("C6", others[1].get("claim_refs") or [])

    def test_orphaned_claim_is_repaired_without_rewriting_the_script(self):
        draft = self._paraphrased_draft()
        repair = {"mappings": [{"claim_id": "C6", "section_index": 2,
                                "narration_anchor": "Coal output climbed to 55 million tons by 1951"}]}
        result, calls = self._generate(draft, repair)
        # The number-owner method maps the paraphrased claim deterministically,
        # so the LLM repair pass is not needed for this draft at all.
        self.assertEqual((calls["draft"], calls["repair"]), (1, 0))
        self.assertIn("C6", result["sections"][2]["claim_refs"])
        self.assertEqual([s["narration"] for s in result["sections"]],
                         [s["narration"] for s in draft["sections"]])
        self.assertTrue(result["claim_integrity"]["passed"])
        self.assertEqual(result["claim_repair_audit"][0]["claim_id"], "C6")
        self.assertEqual(result["claim_repair_audit"][0]["method"], "number_owner")
        self.assertEqual(result["editorial_validation"]["claim_count"], 16)
        self.assertEqual(result["editorial_validation"]["claim_coverage"], 1.0)

    def test_production_fails_closed_when_the_repair_cannot_be_verified(self):
        # C6's sentence is gone, so no spoken-number evidence exists and the
        # deterministic number-owner method cannot map it: a bad LLM anchor
        # must still fail the build closed. The claim text is also made
        # non-speakable (no chapter vocabulary overlap) so the editorial
        # speak-in-place repair cannot mask the fail-closed contract.
        draft = _orphan(documentary_script(), keep_sentence=False)
        draft["claims"][5]["text"] = ("Zephyr quartz telemetry calibrations "
                                      "completed quarterly.")
        repair = {"mappings": [{"claim_id": "C6", "section_index": 2,
                                "narration_anchor": "A sentence the chapter never speaks"}]}
        with self.assertRaises(claim_integrity.ClaimIntegrityError) as caught:
            self._generate(draft, repair)
        message = str(caught.exception)
        self.assertIn("Claims are not mapped to narration via claim_refs: C6.", message)
        self.assertIn("claim_orphaned", message)
        self.assertEqual(caught.exception.report["summary"]["orphaned_claim_count"], 1)

    def test_failed_editorial_attempts_retain_rejected_candidates_and_complete_reports(self):
        draft = _orphan(documentary_script(), keep_sentence=False)
        # Non-speakable claim text (no chapter vocabulary overlap): the
        # editorial speak-in-place repair must not short-circuit the
        # three-attempt rejection record this test pins.
        draft["claims"][5]["text"] = ("Zephyr quartz telemetry calibrations "
                                      "completed quarterly.")
        repair = {"mappings": [{"claim_id": "C6", "section_index": 2,
                                "narration_anchor": "A sentence the chapter never speaks"}]}
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"AI_STUDIO_LONGFORM_DIAGNOSTICS_DIR": directory}):
            with self.assertRaises(claim_integrity.ClaimIntegrityError):
                self._generate(draft, repair)
            paths = sorted(Path(directory).glob("run-*/attempt-*-editorial.json"))
            self.assertEqual(len(paths), 3)
            for number, path in enumerate(paths, 1):
                payload = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(payload["attempt"], number)
                self.assertEqual(payload["status"], "REJECTED_NOT_FOR_RELEASE")
                self.assertEqual(payload["failed_stage"], "editorial")
                self.assertEqual(payload["error_type"], "ClaimIntegrityError")
                self.assertFalse(payload["claim_integrity"]["passed"])
                self.assertIn("claim_orphaned", {item["code"] for item in payload["claim_integrity"]["issues"]})
                self.assertEqual(payload["candidate"]["claims"][5]["claim_id"], "C6")
                self.assertNotIn("C6", payload["candidate"]["sections"][2]["claim_refs"])

    def test_parsed_but_incomplete_candidates_are_retained_as_unapproved(self):
        draft = documentary_script()
        draft["sections"] = draft["sections"][:1]
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"AI_STUDIO_LONGFORM_DIAGNOSTICS_DIR": directory}):
            with self.assertRaisesRegex(ValueError, "six or more"):
                self._generate(draft, {"mappings": []})
            paths = sorted(Path(directory).glob("run-*/attempt-*-structure.json"))
            self.assertEqual(len(paths), 3)
            self.assertTrue(all(json.loads(path.read_text())["status"] == "REJECTED_NOT_FOR_RELEASE"
                                for path in paths))

    def test_unexpected_claim_repair_failure_preserves_candidate_and_original_error(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"AI_STUDIO_LONGFORM_DIAGNOSTICS_DIR": directory}), \
             patch.object(script_engine, "_repair_claim_integrity", side_effect=RuntimeError("repair failed")):
            with self.assertRaisesRegex(RuntimeError, "repair failed"):
                self._generate(documentary_script(), {"mappings": []})
            paths = list(Path(directory).glob("run-*/attempt-01-preflight.json"))
            self.assertEqual(len(paths), 1)
            payload = json.loads(paths[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["error_type"], "RuntimeError")
            self.assertEqual(payload["candidate"]["claims"][5]["claim_id"], "C6")
            self.assertIn("issues", payload["claim_integrity"])

    def test_valid_references_need_no_repair_call(self):
        draft = documentary_script()
        result, calls = self._generate(draft, {"mappings": []})
        self.assertEqual((calls["draft"], calls["repair"]), (1, 0))
        self.assertNotIn("claim_repair_audit", result)
        self.assertTrue(result["claim_integrity"]["passed"])

    def test_unsupported_numbers_are_cut_before_rewriting_the_documentary(self):
        draft = documentary_script()
        chapter = draft["sections"][0]
        original = chapter["narration"]
        unsupported = "An unrelated experiment reported 987654 cats."
        chapter["narration"] += "\n\n" + unsupported
        result, calls = self._generate(draft, {"mappings": []})
        self.assertEqual(calls, {"draft": 1, "repair": 1})
        self.assertTrue(result["claim_integrity"]["passed"])
        self.assertEqual(result["sections"][0]["narration"], original)
        self.assertEqual(result["narration_repair_audit"][0]["sentence"], unsupported)
        self.assertEqual(result["claims"], claim_integrity.normalize_script(draft)[0]["claims"])

    def test_numeric_cut_cannot_remove_a_claim_anchor(self):
        draft = documentary_script()
        chapter = draft["sections"][0]
        claim = draft["claims"][0]
        claim["narration_anchor"] = "An unrelated experiment"
        chapter["narration"] += "\n\nAn unrelated experiment reported 987654 cats."
        self.assertIn(claim["claim_id"], chapter["claim_refs"])
        repaired, cuts = claim_integrity.trim_unsupported_narration(
            draft, claim_integrity.analyze_claim_integrity(draft))
        self.assertEqual(cuts, [])
        self.assertEqual(repaired, draft)

    def test_numeric_cut_applies_while_unrelated_orphan_error_remains(self):
        """Cuts are independently correct: removing narration that states
        unowned numbers must not be reverted just because an unrelated
        orphaned claim still fails elsewhere in the report."""
        draft = documentary_script()
        chapter = draft["sections"][0]
        original = chapter["narration"]
        unsupported = "An unrelated experiment reported 987654 cats."
        chapter["narration"] += "\n\n" + unsupported
        # An orphaned claim elsewhere: an error the cut cannot fix.
        draft["claims"].append({
            "claim_id": "C99", "claim_type": "fact", "status": "narrated",
            "text": "The observatory archives preserve the original plates.",
            "source_ids": ["S1"], "evidence": "Archives hold the original plates."})
        report = claim_integrity.analyze_claim_integrity(draft)
        self.assertTrue(any(i["code"] == "claim_orphaned" and i.get("claim_id") == "C99"
                            for i in report["issues"]), report["issues"])
        self.assertFalse(report["passed"])
        repaired, cuts = claim_integrity.trim_unsupported_narration(draft, report)
        self.assertEqual(len(cuts), 1)
        self.assertEqual(repaired["sections"][0]["narration"], original)
        after = claim_integrity.analyze_claim_integrity(repaired)
        # The cut applied; the unrelated orphan stays visible for the next
        # repair pass; no new issue was introduced.
        self.assertTrue(any(i["code"] == "claim_orphaned" and i.get("claim_id") == "C99"
                            for i in after["issues"]))
        self.assertFalse(any(i["code"] == "unsupported_numeric_narration"
                             for i in after["issues"]))

    def test_language_rejected_whole_script_cuts_fall_back_to_safe_sections(self):
        """When cutting every unsupported sentence breaks one chapter's
        language ratio, the repair must still apply the cuts whose sections
        stay compliant instead of abandoning all of them."""
        from core import script_engine
        draft = documentary_script()
        # Two sections with independently cuttable numeric sentences.
        draft["sections"][0]["narration"] += "\n\nAn unrelated experiment reported 987654 cats."
        draft["sections"][1]["narration"] += "\n\nA stray measurement listed 123456 widgets."
        report = claim_integrity.analyze_claim_integrity(draft)
        errors = [i for i in report["issues"] if i["severity"] == "error"]
        self.assertGreaterEqual(len(errors), 2)

        real_language_check = script_engine.validate_longform_language

        def language_check(candidate, language="hinglish"):
            # Reject only when BOTH sections were cut in one pass.
            texts = " ".join(str(s.get("narration") or "") for s in candidate["sections"])
            if "987654" not in texts and "123456" not in texts:
                raise script_engine.LongformLanguageError("chapter ratio broken")
            return real_language_check(candidate, language)

        with patch.object(script_engine, "validate_longform_language",
                          side_effect=language_check):
            repaired = script_engine._repair_claim_integrity(
                draft, trim_numeric_narration=True)
        cuts = repaired.get("narration_repair_audit") or []
        self.assertTrue(cuts, "expected at least one language-safe cut")
        applied = " ".join(str(s.get("narration") or "") for s in repaired["sections"])
        self.assertNotIn("987654 cats", applied)
        # At most one of the two cuttable sentences may have been dropped in
        # the fallback path; neither may survive together with a broken
        # language contract.
        self.assertTrue("123456 widgets" in applied or "987654 cats" not in applied)

    def test_numeric_cut_resolves_dependent_empty_reference_error(self):
        draft = documentary_script()
        draft["sections"].append({
            "title": "Closing thought", "claim_refs": [],
            "narration": "What should we learn from this? An unrelated experiment reported 987654 cats.",
        })
        report = claim_integrity.analyze_claim_integrity(draft)
        self.assertTrue(any(issue["code"] == "section_without_claim_refs" and issue["severity"] == "error"
                            for issue in report["issues"]))
        repaired, cuts = claim_integrity.trim_unsupported_narration(draft, report)
        self.assertEqual(len(cuts), 1)
        self.assertEqual(repaired["sections"][-1]["narration"], "What should we learn from this?")
        self.assertTrue(claim_integrity.analyze_claim_integrity(repaired)["passed"])

    def test_short_chapter_expansion_repairs_the_editorial_floor(self):
        """An under-45-word chapter is grown in place with the same numbers
        instead of forcing a whole-script rewrite (dispatch49793390165)."""
        from core import llm, script_engine
        draft = documentary_script()
        original = " ".join(draft["claims"][i]["text"] for i in (0, 1))
        draft["sections"][0]["narration"] = original
        self.assertLess(len(original.split()), 45)
        expanded = (original +
                    " Engineers compared those figures with the ministry ledgers"
                    " and found the margins consistent across both reports, so"
                    " the closing records repeat the same totals without"
                    " adjustment or later reinterpretation of the archive.")
        self.assertGreaterEqual(len(expanded.split()), 45)
        reply = json.dumps({"sections": [{"index": 0, "narration": expanded}]})
        with patch.object(llm, "configured_providers", return_value=[{"name": "test"}]), \
                patch.object(llm, "complete", return_value=reply):
            result = script_engine._expand_short_longform_chapters(draft, "english")
        self.assertIsNotNone(result)
        self.assertEqual(result["sections"][0]["narration"], expanded)
        # Every other section stays byte-identical; claim refs untouched.
        for index in range(1, 7):
            self.assertEqual(result["sections"][index], draft["sections"][index])
        self.assertEqual(result["sections"][0]["claim_refs"],
                         draft["sections"][0]["claim_refs"])

    def test_short_chapter_expansion_rejects_number_changing_output(self):
        """Expansion that invents or drops a number is refused; the caller
        regenerates instead of accepting an unsupported chapter."""
        from core import llm, script_engine
        draft = documentary_script()
        original = " ".join(draft["claims"][i]["text"] for i in (0, 1))
        draft["sections"][0]["narration"] = original
        bad = original + " Later audits revised the total to 4400 units in 1972."
        reply = json.dumps({"sections": [{"index": 0, "narration": bad}]})
        with patch.object(llm, "configured_providers", return_value=[{"name": "test"}]), \
                patch.object(llm, "complete", return_value=reply):
            self.assertIsNone(
                script_engine._expand_short_longform_chapters(draft, "english"))

    def test_short_chapter_falls_back_to_editorial_rewrite_when_expansion_fails(self):
        """When no provider can safely grow the chapter, the flow keeps the
        bounded editorial-rewrite retry path."""
        from core import llm
        draft = documentary_script()
        original = " ".join(draft["claims"][i]["text"] for i in (0, 1))
        draft["sections"][0]["narration"] = original
        prompts = []

        def ask(prompt, *, model_offset=0):
            prompts.append(prompt)
            return json.dumps(draft)

        still_short = json.dumps({"sections": [{"index": 0, "narration": original}]})
        with patch.object(script_engine, "_ask_gemini", side_effect=ask), \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=112), \
                patch.object(script_engine, "_model_beats", return_value=[{
                    "narration_anchor": "The surviving records are incomplete",
                    "visual_prompt": "Archival ledger on a desk",
                    "visual_type": "archival", "subject": "ledger",
                    "keywords": ["ledger"], "search_queries": ["archive ledger"]}]), \
                patch.object(script_engine.gemini_policy, "last_usage", return_value=None), \
                patch.object(llm, "configured_providers", return_value=[{"name": "test"}]), \
                patch.object(llm, "complete", return_value=still_short):
            with self.assertRaises(ValueError):
                script_engine.generate_longform_script(
                    "Japan's miracle", "history", duration_min=2, duration_max=3,
                    language="english")
        self.assertTrue(any("EDITORIAL REPAIR REQUIRED" in prompt
                            for prompt in prompts), "expected the rewrite retry")

    def test_speak_orphaned_claims_narrates_the_audited_text_in_place(self):
        """Dispatch49929113964: the model tail-dropped ledger claims, so no
        section stated them. The audited claim text must be spoken verbatim
        in the best-matching chapter and mapped — never invented."""
        from core import script_engine
        draft = documentary_script()
        extra = {"claim_id": "C99", "claim_type": "fact",
                 "text": "Factory production targets were rewritten during "
                         "the occupation year of reconstruction.",
                 "source_ids": ["S1"], "evidence": "Report1, table2"}
        draft["claims"].append(extra)
        before = claim_integrity.analyze_claim_integrity(draft)
        self.assertIn("claim_orphaned", _codes(before))
        self.assertTrue(any(i.get("claim_id") == "C99" for i in before["issues"]))
        result = script_engine._speak_orphaned_claims(draft, "english")
        self.assertIsNotNone(result)
        mapped = [s for s in result["sections"] if "C99" in (s.get("claim_refs") or [])]
        self.assertEqual(len(mapped), 1)
        self.assertIn(extra["text"], mapped[0]["narration"])
        after = claim_integrity.analyze_claim_integrity(result)
        self.assertNotIn("claim_orphaned", _codes(after))
        self.assertTrue(after["passed"], after["issues"])

    def test_speak_orphaned_claims_never_narrates_into_the_outro(self):
        """Audit 01 root cause: the exclusion set named "resolved_outro", a
        section type the documentary contract never emits (the prompt, the
        alias table and ``validate_documentary_script`` all use ``outro``), so
        the closing chapter was always eligible and an orphan whose wording
        matched it was appended there — contradicting the function contract
        and moving a sourced fact out of the argument into the sign-off."""
        from core import script_engine
        draft = documentary_script()
        # Worded to overlap the outro chapter ("What the miracle left behind",
        # "documented record", "legend") more than any body chapter, which is
        # exactly the case the broken exclusion set used to select.
        text = ("The miracle was a documented record that left behind "
                "a legend nobody could verify afterwards.")
        draft["claims"].append({"claim_id": "C99", "claim_type": "analysis",
                                "text": text, "source_ids": ["S1"],
                                "evidence": "Report1, conclusion"})
        before = claim_integrity.analyze_claim_integrity(draft)
        self.assertIn("claim_orphaned", _codes(before))
        result = script_engine._speak_orphaned_claims(draft, "english")
        self.assertIsNotNone(result, "the orphan should still be narrated somewhere")
        from core.documentary_editorial_engine import _ALIASES
        for section in result["sections"]:
            kind = str(section.get("section_type") or "").strip().lower()
            kind = _ALIASES.get(kind, kind)
            if kind in {"cold_open", "outro"}:
                self.assertNotIn(text, section["narration"],
                                 f"orphaned claim was narrated into the {kind} chapter")
        mapped = [s for s in result["sections"] if "C99" in (s.get("claim_refs") or [])]
        self.assertEqual(len(mapped), 1, "the claim must be owned by exactly one chapter")
        self.assertNotIn(mapped[0]["section_type"], {"cold_open", "outro"})

    def test_speak_orphaned_claims_excludes_outro_aliases(self):
        """``ending``/``conclusion`` alias to outro in the editorial contract."""
        from core import script_engine
        for alias in ("ending", "conclusion"):
            with self.subTest(section_type=alias):
                draft = documentary_script()
                draft["sections"][-1]["section_type"] = alias
                text = ("The miracle was a documented record that left behind "
                        "a legend nobody could verify afterwards.")
                draft["claims"].append({"claim_id": "C99", "claim_type": "analysis",
                                        "text": text, "source_ids": ["S1"],
                                        "evidence": "Report1, conclusion"})
                result = script_engine._speak_orphaned_claims(draft, "english")
                if result is None:
                    continue  # refusing to repair is always safe
                self.assertNotIn(text, result["sections"][-1]["narration"])

    def test_speak_orphaned_claims_maps_a_spoken_claim_without_duplicating_it(self):
        """A claim whose sentence survived but whose ref was dropped gets
        only the ref back — narration is not duplicated."""
        from core import script_engine
        draft = documentary_script()
        sentence = "Coal production reached 55 million tons in 1951."
        for section in draft["sections"]:
            if sentence in str(section.get("narration") or ""):
                section["claim_refs"].remove("C6")
                break
        else:
            self.fail("fixture sentence not found")
        result = script_engine._speak_orphaned_claims(draft, "english")
        self.assertIsNotNone(result)
        owners = [s for s in result["sections"] if "C6" in (s.get("claim_refs") or [])]
        self.assertEqual(len(owners), 1)
        self.assertEqual(owners[0]["narration"].count(sentence), 1)
        self.assertTrue(claim_integrity.analyze_claim_integrity(result)["passed"])

    def test_editorial_hook_speaks_orphaned_claims_before_rewrite(self):
        """An orphan that deterministic mapping cannot fix (never spoken)
        is narrated in place by the editorial hook instead of burning a
        whole-script rewrite."""
        from core import llm
        draft = documentary_script()
        draft["claims"].append({
            "claim_id": "C99", "claim_type": "fact",
            "text": "Factory production targets were rewritten during "
                    "the occupation year of reconstruction.",
            "source_ids": ["S1"], "evidence": "Report1, table2"})
        prompts = []

        def ask(prompt, *, model_offset=0):
            if "You are repairing the claim ledger" in prompt:
                return '{"mappings":[]}'
            prompts.append(prompt)
            return json.dumps(draft)

        # 120 WPM leaves headroom for the extra spoken claim sentence above
        # the fixture's usual pre-synthesis ceiling at 112.
        with patch.object(script_engine, "_ask_gemini", side_effect=ask), \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=120), \
                patch.object(script_engine, "_model_beats", return_value=[{
                    "narration_anchor": "The surviving records are incomplete",
                    "visual_prompt": "Archival ledger on a desk",
                    "visual_type": "archival", "subject": "ledger",
                    "keywords": ["ledger"], "search_queries": ["archive ledger"]}]), \
                patch.object(script_engine.gemini_policy, "last_usage",
                             return_value=None), \
                patch.object(llm, "configured_providers",
                             return_value=[{"name": "test"}]), \
                patch.object(llm, "complete",
                             return_value=json.dumps({"sections": []})):
            result = script_engine.generate_longform_script(
                "Japan's miracle", "history", duration_min=2, duration_max=3,
                language="english", verify_sources=False)
        self.assertTrue(result["claim_integrity"]["passed"],
                        result["claim_integrity"])
        mapped = [s for s in result["sections"]
                  if "C99" in (s.get("claim_refs") or [])]
        self.assertEqual(len(mapped), 1)
        # No rewrite was needed: the repair is deterministic and in place.
        self.assertNotIn("EDITORIAL REPAIR REQUIRED",
                         "\n".join(prompts))

    def test_malformed_editorial_retry_uses_remaining_attempt(self):
        draft = documentary_script()
        malformed = RuntimeError("Gemini returned invalid JSON; all configured fallback providers failed.")
        # Sentence removed: the orphan survives deterministic repair, forcing
        # the editorial-repair prompt path this test exercises.
        rejected = _orphan(documentary_script(), keep_sentence=False)
        # Non-speakable claim text keeps the orphan on the EDITORIAL REPAIR
        # rewrite path this test exercises (speak-in-place cannot map it).
        rejected["claims"][5]["text"] = ("Zephyr quartz telemetry calibrations "
                                         "completed quarterly.")
        requests = []

        def ask(prompt, *, model_offset=0):
            if "You are repairing the claim ledger" in prompt:
                return '{"mappings":[]}'
            requests.append((prompt, model_offset))
            if model_offset == 1:
                raise malformed
            return json.dumps(rejected if model_offset == 0 else draft)

        with patch.object(self, "_ask", return_value=(ask, {})):
            result, _ = self._generate(draft, {})
        self.assertTrue(result["claim_integrity"]["passed"])
        self.assertEqual([offset for _, offset in requests], [0, 1, 2])
        self.assertIn("EDITORIAL REPAIR REQUIRED", requests[1][0])
        self.assertNotIn("EDITORIAL REPAIR REQUIRED", requests[2][0])
        self.assertIn("english narration", requests[2][0])

    def test_failed_source_fetches_are_refetched_before_any_rewrite(self):
        """Rate-limited URLs get a bounded refetch (cached successes are not
        re-fetched) before the expensive full regeneration path runs."""
        from core import documentary_research_engine as research
        draft = documentary_script()
        ask, _ = self._ask(draft, {})
        thin = {
            "status": "BLOCKED", "source_count": 8, "retrieved_source_count": 5,
            "failed_source_count": 3, "claim_count": 16,
            "source_text_supported_claim_count": 3, "unsupported_claim_count": 13,
            "sources": [{"status": "failed", "url": "https://example.org/blocked"}],
            "claims": [],
        }
        with patch.object(research, "documentary_source_packet", return_value=[]), \
                patch.object(research, "audit_documentary_sources",
                             side_effect=[thin, {"status": "PASS"}]) as audit, \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=110), \
                patch.object(script_engine, "_complete_storyboard_safely",
                             side_effect=lambda script, *_: script), \
                patch.object(script_engine.time, "sleep") as sleep, \
                patch.object(script_engine, "_ask_gemini", side_effect=ask):
            result = script_engine.generate_longform_script(
                "Hubble repair history", "science", duration_min=2,
                duration_max=3, language="english", verify_sources=True)
        # One bounded refetch round: the second audit PASSed, so no rewrite.
        self.assertEqual(audit.call_count, 2)
        sleep.assert_called_once_with(20.0)
        self.assertTrue(result["claim_integrity"]["passed"])

    def test_claim_mismatch_without_fetch_failures_is_not_refetched(self):
        """Refetching cannot fix a lexical mismatch on an already-fetched
        page: no sleep, straight to the existing repair path."""
        from core import documentary_research_engine as research
        draft = documentary_script()
        report = {
            "status": "BLOCKED", "source_count": 8, "retrieved_source_count": 8,
            "failed_source_count": 0, "claim_count": 16,
            "source_text_supported_claim_count": 15, "unsupported_claim_count": 1,
            "sources": [{"status": "retrieved", "url": "https://example.org/ok",
                         "final_url": "https://example.org/ok"}],
            "claims": [{"claim_id": "C1", "claim_text": "x",
                        "status": "source_text_not_found",
                        "source_ids": ["S1"], "supporting_passage": ""}],
        }
        ask, _ = self._ask(draft, {})
        with patch.object(research, "documentary_source_packet", return_value=[]), \
                patch.object(research, "audit_documentary_sources",
                             return_value=report) as audit, \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=110), \
                patch.object(script_engine, "_complete_storyboard_safely",
                             side_effect=lambda script, *_: script), \
                patch.object(script_engine.time, "sleep") as sleep, \
                patch.object(script_engine, "_ask_gemini", side_effect=ask):
            with self.assertRaises(research.DocumentarySourceAuditError):
                script_engine.generate_longform_script(
                    "Hubble repair history", "science", duration_min=2,
                    duration_max=3, language="english", verify_sources=True)
        # No transient failures -> no refetch sleeps, straight to the
        # existing repair/rewrite path (which failed here, as expected).
        sleep.assert_not_called()
        self.assertGreaterEqual(audit.call_count, 1)

    def test_live_source_failure_requests_a_new_evidence_draft(self):
        from core import documentary_research_engine as research
        draft = documentary_script()
        report = {
            "status": "BLOCKED", "source_count": 1, "retrieved_source_count": 0,
            "claim_count": 1, "source_text_supported_claim_count": 0,
            "sources": [{"status": "failed", "url": "https://example.org/unavailable"}],
            "claims": [{"status": "source_text_not_found", "claim_id": "C1",
                        "claim_text": "A fact", "source_ids": ["S1"], "supporting_passage": ""}],
        }
        ask, _ = self._ask(draft, {})
        with patch.object(script_engine, "_ask_gemini", side_effect=ask), \
                patch.object(research, "documentary_source_packet", return_value=[]), \
                patch.object(research, "audit_documentary_sources",
                             side_effect=[report, {"status": "PASS"}]) as audit, \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=110), \
                patch.object(script_engine, "_complete_storyboard_safely", side_effect=lambda script, *_: script):
            result = script_engine.generate_longform_script(
                "Japan's miracle", "history", duration_min=2, duration_max=3,
                language="english", verify_sources=True)
            retry_prompt = script_engine._ask_gemini.call_args.args[0]
        self.assertEqual(audit.call_count, 2)
        self.assertIn("LIVE SOURCE AUDIT FAILED", retry_prompt)
        self.assertIn("https://example.org/unavailable", retry_prompt)
        self.assertTrue(result["claim_integrity"]["passed"])


    def test_passage_cache_seeds_the_packet_when_live_fetches_fail(self):
        """When live fetching is starved (host bans: 4/12 pages on
        49733276997), successful pages saved by earlier runs re-enter the
        packet so the grounded, source-audited ledger path still runs."""
        from core import documentary_research_engine as research
        from core import documentary_claim_ledger as ledger_mod
        draft = documentary_script()
        ask, _ = self._ask(draft, {})
        lead = {"url": "https://live.example/a", "title": "A", "publisher": "Pub"}
        seeds = [
            {"url": f"https://seed{i}.example/report", "title": f"Report {i}",
             "publisher": f"seed{i}.example",
             "passages": ["Hubble servicing mission text. " * 8],
             "retrieved_at": "2026-12-16", "license": "", "from_cache": True}
            for i in range(8)
        ]

        def collect(topic, curated, known, minimum, ask_fn, *, exclude=(),
                    exclude_domains=(), discover=None, min_domains=0):
            # Discovery works once; replacement rounds find nothing new.
            return [lead] if not exclude else []

        def packet(leads, fetch, *, topic=None):
            # Every live fetch fails: packet stays empty before seeding.
            return []

        grounded = {"sources": _sources(), "claims": _claims()}
        prompts = []

        def recording_ask(prompt, *, model_offset=0):
            prompts.append(prompt)
            return ask(prompt, model_offset=model_offset)

        with patch.object(research, "documentary_reference_leads",
                          return_value=[lead]), \
                patch.object(research, "documentary_source_packet",
                             side_effect=packet), \
                patch.object(research, "load_cached_source_rows",
                             return_value=seeds), \
                patch.object(research, "audit_documentary_sources",
                             return_value={"status": "PASS"}), \
                patch.object(ledger_mod, "collect_documentary_leads",
                             side_effect=collect), \
                patch.object(ledger_mod, "propose_claim_ledger",
                             return_value=grounded), \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=110), \
                patch.object(script_engine, "_complete_storyboard_safely",
                             side_effect=lambda script, *_: script), \
                patch.object(script_engine, "_ask_gemini",
                             side_effect=recording_ask):
            result = script_engine.generate_longform_script(
                "Hubble repair history", "science", duration_min=2,
                duration_max=3, language="english", verify_sources=True)
        # The seeded packet met the minimums, so the grounded ledger ran and
        # the dossier passed the research-quality gate.
        self.assertGreaterEqual(result["research_quality"]["source_count"], 8)
        self.assertEqual(result["_discovery_stats"]["seeds"], 8)
        self.assertTrue(result["claim_integrity"]["passed"])
        # The grounded-ledger instruction restates the narration language so
        # English ledger data cannot drag the narration into English
        # (dispatch12: 0/1606 Hindi words despite the end-of-prompt style).
        self.assertTrue(any("English reference data" in prompt
                            for prompt in prompts), prompts[:1])

    def test_thin_model_draft_rebuilds_the_ledger_and_arms_the_retry(self):
        """Run49845916491 retrieved pages=15 across domains=8, yet the model
        free-wrote 5 sources / 5 claims after the pre-draft proposal failed.
        The research gate must rebuild the audited ledger from the packet and
        arm the retry with it — never swap claims under an existing
        narration."""
        from core import documentary_research_engine as research
        from core import documentary_claim_ledger as ledger_mod
        thin = documentary_script()
        thin["sources"] = thin["sources"][:5]
        thin["claims"] = thin["claims"][:5]
        full = documentary_script()
        seeds = [
            {"url": f"https://seed{i}.example/report", "title": f"Report {i}",
             "publisher": f"seed{i}.example",
             "passages": ["Hubble servicing mission text. " * 8],
             "retrieved_at": "2026-12-16", "license": "", "from_cache": True}
            for i in range(8)
        ]
        grounded = {"sources": _sources(), "claims": _claims()}
        prompts = []
        draft_calls = {"n": 0}

        def ask(prompt, *, model_offset=0):
            if "You are repairing the claim ledger" in prompt:
                return '{"mappings":[]}'
            prompts.append(prompt)
            draft_calls["n"] += 1
            return json.dumps(thin if draft_calls["n"] == 1 else full)

        propose_calls = {"n": 0}

        def propose(*args, **kwargs):
            propose_calls["n"] += 1
            # Offsets 0/1 = the pre-draft proposal (both starve); offsets 2/3
            # = the research-gate rebuild, which must succeed.
            return None if propose_calls["n"] <= 2 else grounded

        lead = {"url": "https://live.example/a", "title": "A", "publisher": "Pub"}
        with patch.object(research, "documentary_reference_leads",
                          return_value=[lead]), \
                patch.object(research, "documentary_source_packet",
                             return_value=[]), \
                patch.object(research, "load_cached_source_rows",
                             return_value=seeds), \
                patch.object(research, "audit_documentary_sources",
                             return_value={"status": "PASS"}), \
                patch.object(ledger_mod, "collect_documentary_leads",
                             return_value=[lead]), \
                patch.object(ledger_mod, "propose_claim_ledger",
                             side_effect=propose), \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=112), \
                patch.object(script_engine, "_model_beats", return_value=[{
                    "narration_anchor": "The surviving records are incomplete",
                    "visual_prompt": "Archival ledger on a desk",
                    "visual_type": "archival", "subject": "ledger",
                    "keywords": ["ledger"], "search_queries": ["archive ledger"]}]), \
                patch.object(script_engine, "_complete_storyboard_safely",
                             side_effect=lambda script, *_: script), \
                patch.object(script_engine.gemini_policy, "last_usage",
                             return_value=None), \
                patch.object(script_engine, "_ask_gemini", side_effect=ask):
            result = script_engine.generate_longform_script(
                "Hubble repair history", "science", duration_min=2,
                duration_max=3, language="english", verify_sources=True)
        # The pre-draft proposal starved; the gate rebuild armed the retry.
        self.assertEqual(propose_calls["n"], 3)
        self.assertIn("accepted", result["_discovery_stats"].get("ledger_rebuild", ""))
        # Attempt 1 narrated against the installed audited ledger.
        self.assertTrue(any("SOURCE-AUDITED CLAIM LEDGER" in prompt
                            for prompt in prompts), "expected the armed retry")
        self.assertGreaterEqual(result["research_quality"]["source_count"], 8)
        self.assertGreaterEqual(result["research_quality"]["claim_count"], 15)
        self.assertTrue(result["claim_integrity"]["passed"])

    def test_thin_packets_trigger_bounded_replacement_rounds(self):
        """One replacement round is not enough when the first fetch pass is
        degraded: keep discovering fresh leads (never re-fetching seen URLs)
        until the packet meets the minimums or three rounds are exhausted."""
        from core import documentary_research_engine as research
        from core import documentary_claim_ledger as ledger_mod
        draft = documentary_script()
        ask, _ = self._ask(draft, {})
        lead = {"url": "https://example.org/curated", "title": "Curated",
                "publisher": "Pub"}
        collect_calls = []
        packet_calls = []

        def collect(topic, curated, known, minimum, ask_fn, *, exclude=(),
                    exclude_domains=(), discover=None, min_domains=0):
            collect_calls.append({"curated": list(curated),
                                  "exclude": sorted(exclude),
                                  "exclude_domains": sorted(exclude_domains)})
            if len(collect_calls) == 1:
                return [lead]
            # Every replacement round offers a fresh URL.
            return [{"url": f"https://example.org/round-{len(collect_calls)}",
                     "title": "R", "publisher": "Pub"}]

        def packet(leads, fetch, *, topic=None):
            packet_calls.append([row["url"] for row in leads])
            # Always thin: one page, one domain — never meets the minimums.
            return [{"url": row["url"], "passage": "text " * 40,
                     "title": row.get("title", "")} for row in leads]

        with patch.object(research, "documentary_reference_leads",
                          return_value=[lead]), \
                patch.object(research, "documentary_source_packet",
                             side_effect=packet), \
                patch.object(research, "audit_documentary_sources",
                             return_value={"status": "PASS"}), \
                patch.object(ledger_mod, "collect_documentary_leads",
                             side_effect=collect), \
                patch.object(script_engine, "research_topic", return_value=[]), \
                patch.object(script_engine, "longform_target_wpm", return_value=110), \
                patch.object(script_engine, "_complete_storyboard_safely",
                             side_effect=lambda script, *_: script), \
                patch.object(script_engine, "_ask_gemini", side_effect=ask):
            result = script_engine.generate_longform_script(
                "Hubble repair history", "science", duration_min=2,
                duration_max=3, language="english", verify_sources=True)
        # 1 initial collection + exactly 3 bounded replacement rounds.
        self.assertEqual(len(collect_calls), 4, collect_calls)
        # Each replacement round excludes every URL seen so far.
        self.assertIn("https://example.org/curated", collect_calls[1]["exclude"])
        self.assertIn("https://example.org/round-2", collect_calls[2]["exclude"])
        self.assertIn("https://example.org/round-3", collect_calls[3]["exclude"])
        # ...and diverts discovery AWAY from every domain already attempted:
        # re-proposing the same rate-limited hosts as fresh URLs cannot grow
        # the packet (thin-dossier failures 49647117771/49720260104).
        self.assertIn("example.org", collect_calls[1]["exclude_domains"])
        self.assertIn("example.org", collect_calls[3]["exclude_domains"])
        # Packet grows only with fresh URLs: 1 curated call + 3 rounds.
        self.assertEqual(len(packet_calls), 4, packet_calls)
        self.assertTrue(result["claim_integrity"]["passed"])


    def test_model_mapping_with_paraphrased_anchor_locates_the_sections_sentence(self):
        """Models paraphrase anchors (English claim text never appears
        verbatim in Hinglish narration). The repair may still map when the
        model names the right section and the section's own sentence passes
        the same surface bar."""
        from core import claim_repair
        draft = documentary_script()
        draft = _orphan(draft)  # C6 unmapped
        response = {"mappings": [{
            "claim_id": "C6", "section_index": 2,
            "narration_anchor": "The chapter narrates how coal output climbed "
                                "during those years to the documented figure."}]}
        result, audit = claim_repair.apply_response(draft, response, {})
        self.assertIn("C6", result["sections"][2]["claim_refs"])
        self.assertEqual(audit[0]["method"], "model_section_located")
        self.assertEqual(audit[0]["verification_status"], "pending_human")
        # The recorded anchor is a real sentence of that section.
        self.assertIn(audit[0]["anchor"], result["sections"][2]["narration"])

    def test_model_mapping_is_still_rejected_when_no_sentence_supports_the_claim(self):
        """Location fallback must not become a loophole: a wrong section (or
        a claim no sentence supports) still rejects the whole response."""
        from core import claim_repair
        draft = documentary_script()
        draft = _orphan(draft)
        # Section 0 never speaks C6's coal figures.
        response = {"mappings": [{
            "claim_id": "C6", "section_index": 0,
            "narration_anchor": "paraphrased anchor that appears nowhere"}]}
        with self.assertRaises(ValueError):
            claim_repair.apply_response(draft, response, {})


if __name__ == "__main__":
    unittest.main()
