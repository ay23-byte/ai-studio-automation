import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import db, projects, script_engine, script_studio, workspace

SCRIPT = {
    "title": "Quantum mechanics",
    "scenes": [
        {"label": "Opening", "say": "A laboratory experiment shows how an individual particle can behave.", "image": "Lab"},
        {"label": "Example", "say": "Many measurements together reveal a recognizable pattern that can be predicted.", "image": "Diagram"},
        {"label": "Conclusion", "say": "We use that pattern to test the mathematical rules with careful repeated observations.",
         "image": "Experiment"},
    ],
    "sources": [
        {"source_id": "S1", "title": "First experiment", "publisher": "Example Lab", "url": "https://example.org/experiment"},
    ],
    "claims": [
        {"claim_id": "C1", "text": "Measurements reveal a pattern.", "source_ids": ["S1"], "evidence": "Figure 1."},
    ],
    "content_qa": {"status": "PASS"},
}


class ScriptStudioTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(directory) / "studio.sqlite"))
        db.init_db()
        self.project = projects.create_project("Short brief", "Quantum mechanics", "shorts", "english")
        self.plan = workspace.propose(self.project, "Explain an experiment.")
        workspace.approve(self.project, self.plan)
        with patch.object(script_engine, "generate_shorts_script", return_value=SCRIPT):
            workspace.run(self.project, self.plan)

    def test_import_once_then_save_new_revision_without_mutating_source(self):
        first = script_studio.import_plan(self.project, self.plan)
        self.assertEqual(script_studio.import_plan(self.project, self.plan), first)
        original = script_studio.get_revision(self.project, first)
        self.assertEqual(original["script"], SCRIPT)
        reordered = {**SCRIPT, "scenes": list(reversed(SCRIPT["scenes"])), "language": "hindi"}
        edited = script_studio.save_revision(self.project, first, reordered)
        current = script_studio.get_revision(self.project, edited)
        self.assertEqual(current["version"], 2)
        self.assertEqual(current["script"]["language"], "english")
        self.assertEqual(current["script"]["scenes"][0]["label"], "Conclusion")
        self.assertNotIn("content_qa", current["script"])
        self.assertEqual(script_studio.get_revision(self.project, first)["script"], SCRIPT)
        with self.assertRaises(script_studio.RevisionConflict):
            script_studio.save_revision(self.project, first, reordered)

    def test_source_review_required_for_claim_and_never_reused_across_edits(self):
        version = script_studio.import_plan(self.project, self.plan)
        dossier = script_studio.evidence_dossier(self.project, version)
        self.assertFalse(dossier["fact_check_complete"])
        self.assertEqual(dossier["claims"][0]["valid_source_ids"], ["S1"])
        with self.assertRaisesRegex(ValueError, "linked source"):
            script_studio.save_review(self.project, version, "claims", "C1", "verified", "Inspected figure.")
        script_studio.save_review(self.project, version, "sources", "S1", "reviewed", "I inspected Figure 1.")
        script_studio.save_review(self.project, version, "claims", "C1", "verified", "The figure supports the claim.")
        edited = script_studio.save_revision(self.project, version, {**SCRIPT, "title": "New version"})
        self.assertIsNone(script_studio.evidence_dossier(self.project, edited)["claims"][0]["review"])
        script_studio.save_review(self.project, version, "sources", "S1", "needs_correction", "The link is invalid.")
        self.assertEqual(script_studio.evidence_dossier(self.project, version)["claims"][0]["review"]["status"], "pending")

    def test_project_scope_and_draft_validation(self):
        other = projects.create_project("Second project", "Thermodynamics", "shorts", "english")
        version = script_studio.import_plan(self.project, self.plan)
        self.assertEqual(script_studio.list_completed_plans(other), [])
        with self.assertRaises(projects.ProjectNotFound):
            script_studio.get_revision(other, version)
        with self.assertRaises(projects.ProjectNotFound):
            script_studio.save_review(other, version, "sources", "S1", "reviewed", "Wrong project.")
        with self.assertRaisesRegex(ValueError, "scenes"):
            script_studio.save_revision(self.project, version, {"title": "Bad shape", "scenes": [1]})
        edited = script_studio.save_revision(self.project, version, {"title": "Incomplete", "scenes": [{"say": ""}]})
        self.assertEqual(script_studio.check_draft(script_studio.get_revision(self.project, edited))["status"], "FAIL")

    def test_v6_upgrade_preserves_completed_drafts(self):
        with db.transaction() as conn:
            conn.execute("DROP TABLE script_reviews")
            conn.execute("DROP TABLE script_revisions")
            conn.execute("UPDATE schema_meta SET value='6' WHERE key='schema_version'")
        db.init_db()
        backup, = Path(db.DB_PATH).parent.glob("backups/*.sqlite")
        self.assertGreater(backup.stat().st_size, 0)
        revision = script_studio.import_plan(self.project, self.plan)
        self.assertEqual(script_studio.get_revision(self.project, revision)["script"], SCRIPT)

    def test_streamlit_import_and_scene_reorder(self):
        from streamlit.testing.v1 import AppTest

        page = Path(__file__).resolve().parents[1] / "pages" / "6_Script_Studio.py"
        app = AppTest.from_file(str(page)).run()
        next(button for button in app.button if button.label == "Import draft").click().run()
        self.assertFalse(app.exception)
        next(field for field in app.number_input if field.label == "Position").set_value(3)
        next(button for button in app.button if button.label == "Save storyboard version").click().run()
        self.assertFalse(app.exception)
        latest, original = script_studio.list_revisions(self.project, self.plan)
        self.assertEqual(script_studio.get_revision(self.project, latest["id"])["script"]["scenes"][-1]["label"], "Opening")
        self.assertEqual(original["version"], 1)
