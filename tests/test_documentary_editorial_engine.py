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

if __name__ == "__main__":
    unittest.main()
