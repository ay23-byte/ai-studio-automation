import unittest
from core.documentary_editorial_engine import validate_documentary_script

def valid_script():
    sources=[{"source_id":f"S{i}","title":f"Source {i}","publisher":f"Publisher {i}","url":f"https://p{i}.example/report"} for i in range(1,9)]
    kinds=["cold_open","context","case_study","mechanism","expert_perspective","consequences","outro"]
    sections=[]
    for i,kind in enumerate(kinds):
        narration=(f"Chapter {i} investigates the distinctive historical setting and documented context for this stage. "
          f"Researchers compare archival records from period {i} while noting important gaps and limitations. "
          f"These specific findings clarify how chapter {i} changes the broader interpretation of events. "
          f"The chapter also separates documented observations from later interpretations and unresolved questions in record {i}.")
        sections.append({"title":f"Chapter {i}","section_type":kind,"narration":narration,"claim_refs":[f"C{i+1}",f"C{i+8}"]})
    claims=[{"claim_id":f"C{i}","text":f"Checkable claim {i}","claim_type":"fact","source_ids":[f"S{(i%8)+1}"],"evidence":f"Relevant passage {i}"} for i in range(1,16)]
    sections[-1]["claim_refs"].append("C15")
    return {"sources":sources,"claims":claims,"sections":sections}

class DocumentaryEditorialEngineTests(unittest.TestCase):
    def test_accepts_complete_spine_and_claim_ledger(self):
        script=valid_script(); report=validate_documentary_script(script)
        self.assertEqual(report["status"],"PASS"); self.assertEqual(report["claim_coverage"],1.0)
    def test_rejects_missing_cold_open(self):
        s=valid_script(); s["sections"][0]["section_type"]="context"
        with self.assertRaisesRegex(ValueError,"first documentary section"): validate_documentary_script(s)
    def test_rejects_missing_outro(self):
        s=valid_script(); s["sections"][-1]["section_type"]="context"
        with self.assertRaisesRegex(ValueError,"final documentary section"): validate_documentary_script(s)
    def test_rejects_unmapped_claim(self):
        s=valid_script(); s["sections"][-1]["claim_refs"].remove("C15")
        with self.assertRaisesRegex(ValueError,"not mapped"): validate_documentary_script(s)
    def test_rejects_unknown_source(self):
        s=valid_script(); s["claims"][0]["source_ids"]=["S999"]
        with self.assertRaisesRegex(ValueError,"unknown source IDs"): validate_documentary_script(s)
    def test_rejects_unsourced_fact(self):
        s=valid_script(); s["claims"][0]["source_ids"]=[]
        with self.assertRaisesRegex(ValueError,"has no source IDs"): validate_documentary_script(s)
    def test_rejects_short_section(self):
        s=valid_script(); s["sections"][2]["narration"]="Only a few words."
        with self.assertRaisesRegex(ValueError,"too short"): validate_documentary_script(s)
    def test_rejects_repetition(self):
        s=valid_script(); s["sections"][2]["narration"]=s["sections"][1]["narration"]
        with self.assertRaisesRegex(ValueError,"repeats too much"): validate_documentary_script(s)

class SectionFloorConsistencyTests(unittest.TestCase):
    """Audit 01: the editorial floor said "five sections" but the arc requires
    a cold_open, one chapter per required type and an outro, i.e. six. A
    five-section draft always failed on the *missing chapter type* message, so
    the count branch was unreachable and the CI annotation "sections=5" pointed
    readers at the wrong rule. The pre-render check in core.script_engine must
    use the same number as this contract."""

    def test_floor_equals_cold_open_plus_required_plus_outro(self):
        from core.documentary_editorial_engine import MINIMUM_SECTIONS, _REQUIRED
        self.assertEqual(MINIMUM_SECTIONS, len(_REQUIRED) + 2)
        self.assertEqual(MINIMUM_SECTIONS, 6)

    def test_precheck_and_contract_share_one_threshold(self):
        import inspect
        from core import script_engine
        source = inspect.getsource(script_engine.generate_longform_script)
        self.assertIn("MINIMUM_SECTIONS", source,
                      "the pre-render structure check must not hardcode its own count")
        self.assertNotIn("len(sections) < 6", source)

    def test_five_section_draft_hits_the_count_rule(self):
        """valid_script() has seven chapters; five is below the floor, so the
        count message — previously unreachable — is what must fire."""
        s = valid_script()
        s["sections"] = s["sections"][:5]
        with self.assertRaisesRegex(ValueError, "at least 6 sections"):
            validate_documentary_script(s)

    def test_six_sections_but_missing_a_type_names_the_type(self):
        """The count is satisfied at six; the arc gap must still be reported
        as an arc gap, not as a count problem."""
        s = valid_script()
        s["sections"] = [x for x in s["sections"] if x["section_type"] != "consequences"]
        self.assertEqual(len(s["sections"]), 6)
        with self.assertRaisesRegex(ValueError, "missing section types: consequences"):
            validate_documentary_script(s)

    def test_message_lists_the_required_chapter_types(self):
        s = valid_script()
        s["sections"] = s["sections"][:4]
        try:
            validate_documentary_script(s)
        except ValueError as exc:
            for kind in ("case_study", "cold_open", "mechanism", "outro"):
                self.assertIn(kind, str(exc))
        else:
            self.fail("a four-chapter draft must be rejected")


if __name__ == "__main__":
    unittest.main()
