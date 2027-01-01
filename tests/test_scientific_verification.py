"""§9.4/§7.4 deterministic scientific verification of narration/claim text."""
import unittest
from pathlib import Path

from core.scientific_verification import (extract_relations, verify_science,
                                          verify_texts)


class RelationExtractionTests(unittest.TestCase):
    def test_classic_relations_are_extracted(self):
        relations = extract_relations(
            "Newton's second law says F = ma, while momentum is p = mv.")
        self.assertEqual(len(relations), 2)
        self.assertEqual(relations[0][0], "F")

    def test_non_equations_are_not_extracted(self):
        self.assertEqual(extract_relations("The value is blue and calm."), [])
        self.assertEqual(extract_relations("See http://example.com/x=1"), [])


class IdentityVerificationTests(unittest.TestCase):
    def test_newtons_second_law_verifies(self):
        result = verify_science("Objects accelerate because F = ma.")
        self.assertEqual(result.status, "PASS")
        self.assertTrue(any("Newton" in entry for entry in result.verified))

    def test_mass_energy_equivalence_with_superscript_verifies(self):
        result = verify_science("Mass converts to energy via E = mc².")
        self.assertEqual(result.status, "PASS")
        self.assertTrue(any("mass" in entry for entry in result.verified))

    def test_kinematics_relation_verifies(self):
        result = verify_science("Use v = u + at for constant acceleration.")
        self.assertEqual(result.status, "PASS")

    def test_unrecognised_relation_is_escalated_not_passed(self):
        result = verify_science("The flux capacitor equals wibble squared.")
        # no '=' statement → nothing to verify at all
        self.assertEqual(result.status, "PASS")
        result = verify_science("The engine outputs Q = banana * zeta.")
        self.assertEqual(result.status, "REVIEW")
        self.assertTrue(result.review)
        self.assertEqual(result.issues, [])


class ConstantVerificationTests(unittest.TestCase):
    def test_correct_speed_of_light_passes(self):
        result = verify_science("Light travels at 3 × 10^8 m/s in vacuum.")
        # constant name not present → no claim extracted
        self.assertEqual(result.status, "PASS")
        result = verify_science("The speed of light is 3 × 10^8 m/s.")
        self.assertEqual(result.status, "PASS")
        self.assertTrue(any("speed of light" in entry for entry in result.verified))

    def test_wrong_speed_of_light_fails(self):
        result = verify_science("The speed of light is 5 × 10^8 m/s.")
        self.assertEqual(result.status, "FAIL")
        self.assertTrue(any("speed of light" in issue for issue in result.issues))

    def test_wrong_planck_constant_fails(self):
        result = verify_science(
            "Planck's constant is 6.63 × 10^-30 J·s, which sets the quantum scale.")
        self.assertEqual(result.status, "FAIL")
        self.assertTrue(any("Planck" in issue for issue in result.issues))

    def test_value_before_name_is_still_checked(self):
        result = verify_science("About 9 × 10^-30 appears; actually Planck's constant "
                                "is 6.626 × 10^-34 J·s.")
        self.assertEqual(result.status, "PASS")

    def test_gravity_statement_in_common_range_passes(self):
        result = verify_science("Gravity gives 9.8 m/s² at Earth's surface.")
        self.assertEqual(result.status, "PASS")


class MergeTests(unittest.TestCase):
    def test_worst_status_wins_across_texts(self):
        merged = verify_texts([
            "Objects accelerate because F = ma.",
            "The speed of light is 7 × 10^8 m/s.",
        ])
        self.assertEqual(merged.status, "FAIL")
        self.assertTrue(merged.issues)

    def test_review_does_not_mask_an_earlier_fail(self):
        merged = verify_science("The speed of light is 7 × 10^8 m/s; "
                                "also Q = banana * zeta holds.")
        self.assertEqual(merged.status, "FAIL")

    def test_empty_text_is_pass_with_zero_evidence(self):
        result = verify_science("")
        self.assertEqual(result.status, "PASS")
        self.assertEqual(result.evidence["relations_found"], 0)


if __name__ == "__main__":
    unittest.main()


class ContentQAIntegrationTests(unittest.TestCase):
    """§9.4 wired into Shorts content QA (core/content_qa)."""

    def _script(self, scenes):
        return {"title": "Science facts for everyone", "hook": "Watch this",
                "category": "education", "scenes": scenes}

    def test_wrong_constant_fails_shorts_content_qa(self):
        from core.content_qa import validate_shorts_script
        report = validate_shorts_script(self._script([
            {"say": "The speed of light is 5 × 10^8 m/s in vacuum every single time."},
            {"say": "That enormous number is why starlight reaches us at all."},
            {"say": "Scientists have measured this value countless times since."},
        ]), "english")
        self.assertEqual(report["status"], "FAIL")
        self.assertTrue(any("speed of light" in issue for issue in report["issues"]),
                        report["issues"])
        self.assertEqual(report["metrics"]["science_status"], "FAIL")

    def test_correct_science_is_recorded_as_verified(self):
        from core.content_qa import validate_shorts_script
        report = validate_shorts_script(self._script([
            {"say": "Newton's second law F = ma connects force, mass and acceleration."},
            {"say": "Use it whenever you need to find how quickly something speeds up."},
            {"say": "The speed of light is 3 × 10^8 m/s in vacuum, measured precisely."},
        ]), "english")
        self.assertEqual(report["metrics"]["science_status"], "PASS")
        self.assertGreaterEqual(report["metrics"]["science_verified"], 2)


class V2ContentIntegrationTests(unittest.TestCase):
    """§9.4 wired into Production V2 content QA (src/production_v2/qa.py)."""

    def _parts(self, narration):
        import tempfile
        from src.production_v2.models import (Claim, ResearchDossier, Scene,
                                              Script, VisualSpec)
        from src.production_v2.script_engine import ScriptAssessment
        from src.production_v2.topics import TopicHistory
        scene = Scene("s1", narration, VisualSpec("diagram", "diagram"))
        script = Script("physics_short", "A title", "central question", "hook",
                        [scene], "takeaway", claim_ids=["c1"])
        dossier = ResearchDossier("topic", "physics_short", "thesis",
                                  claims=[Claim("c1", "Light speed is constant.")])
        assessment = ScriptAssessment(accepted=True, issues=[], warnings=[])
        history = TopicHistory(Path(tempfile.mkdtemp()) / "history.json")
        return script, dossier, assessment, history

    def test_wrong_constant_fails_v2_content_qa(self):
        from src.production_v2.qa import content
        script, dossier, assessment, history = self._parts(
            "The speed of light is 5 × 10^8 m/s in vacuum.")
        result = content(script, dossier, assessment, history)
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any("speed of light" in issue for issue in result["issues"]),
                        result["issues"])
        self.assertEqual(result["evidence"]["science"]["status"], "FAIL")

    def test_correct_relation_passes_with_evidence(self):
        from src.production_v2.qa import content
        script, dossier, assessment, history = self._parts(
            "Objects accelerate because F = ma, as Newton showed.")
        result = content(script, dossier, assessment, history)
        self.assertEqual(result["evidence"]["science"]["status"], "PASS")
        self.assertTrue(result["evidence"]["science"]["verified"])
        self.assertNotIn("FAIL", result["status"])
