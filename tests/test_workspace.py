import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from core import db, projects, script_engine, workspace


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(directory) / "studio.sqlite"))
        db.init_db()
        self.project = projects.create_project("Video brief", "Quantum mechanics", "shorts", "hinglish")

    def test_proposal_requires_approval_and_persists_output_and_activity(self):
        plan = workspace.propose(self.project, "Start with an everyday analogy.")
        with patch.object(script_engine, "generate_shorts_script", return_value={"title": "Quantum analogy"}) as provider:
            with self.assertRaises(workspace.PlanConflict):
                workspace.run(self.project, plan)
            provider.assert_not_called()
            workspace.approve(self.project, plan)
            provider.assert_not_called()
            workspace.run(self.project, plan)
            provider.assert_called_once_with(
                "Quantum mechanics", category="general", language="hinglish",
                creative_direction="Start with an everyday analogy.",
            )
        saved = workspace.get_plan(self.project, plan)
        self.assertEqual(saved["script"], {"title": "Quantum analogy"})
        self.assertEqual([row["status"] for row in saved["events"]], ["proposed", "approved", "running", "completed"])

    def test_approved_action_runs_the_real_shorts_parser_and_editorial_checks(self):
        projects.update_project(self.project, "Video brief", "Quantum mechanics", "english")
        plan = workspace.propose(self.project, "Compare the scales in simple language.")
        model_output = {"title": "Quantum mechanics", "scenes": [
            {"say": "Quantum mechanics gives us a way to predict how very small physical systems behave.", "image": "Lab"},
            {"say": "A particle can behave in ways that seem unfamiliar when compared with objects we see every day.", "image": "Particle"},
            {"say": "Scientists test these rules by preparing many identical systems and comparing the recorded outcomes.", "image": "Experiment"},
        ]}
        workspace.approve(self.project, plan)
        with patch.object(script_engine, "_ask_gemini", return_value=json.dumps(model_output)) as provider:
            script = workspace.run(self.project, plan)
        self.assertIn("Compare the scales in simple language.", provider.call_args.args[0])
        self.assertEqual(script["content_qa"]["status"], "PASS")
        self.assertEqual(workspace.get_plan(self.project, plan)["script"], script)

    def test_v5_migration_preserves_project_brief(self):
        with db.transaction() as conn:
            conn.execute("DROP TABLE project_plan_events")
            conn.execute("DROP TABLE project_plans")
            conn.execute("UPDATE schema_meta SET value='5' WHERE key='schema_version'")
        db.init_db()
        self.assertEqual(projects.get_project(self.project)["title"], "Video brief")
        self.assertEqual(len(list(Path(db.DB_PATH).parent.glob("backups/*.sqlite"))), 1)
        self.assertEqual(workspace.list_plans(self.project), [])

    def test_project_scope_revision_and_cancellation(self):
        other = projects.create_project("Different brief", "Gravity", "shorts", "english")
        plan = workspace.propose(self.project, "Add one example.")
        self.assertEqual(workspace.list_plans(other), [])
        with self.assertRaises(projects.ProjectNotFound):
            workspace.approve(other, plan)
        workspace.approve(self.project, plan)
        projects.update_project(self.project, "Revised", "Waves", "english")
        with self.assertRaisesRegex(workspace.PlanConflict, "brief changed"):
            workspace.run(self.project, plan)
        workspace.cancel(self.project, plan)
        with self.assertRaises(workspace.PlanConflict):
            workspace.approve(self.project, plan)

    def test_concurrent_execution_claims_only_one_provider_call(self):
        plan = workspace.propose(self.project, "Use a clear analogy.")
        workspace.approve(self.project, plan)
        started, finish = threading.Event(), threading.Event()

        def draft(*args, **kwargs):
            started.set()
            if not finish.wait(5):
                raise TimeoutError
            return {"title": "Draft"}

        with patch.object(script_engine, "generate_shorts_script", side_effect=draft) as provider:
            with ThreadPoolExecutor(max_workers=2) as workers:
                first = workers.submit(workspace.run, self.project, plan)
                try:
                    self.assertTrue(started.wait(5))
                    with self.assertRaises(workspace.PlanConflict):
                        workspace.run(self.project, plan)
                finally:
                    finish.set()
                self.assertEqual(first.result(), {"title": "Draft"})
            provider.assert_called_once()

    def test_longform_runtime_failure_and_news_guard(self):
        long = projects.create_project("Long form", "Materials", "longform", "english")
        news = projects.create_project("News", "Recent discoveries", "news_short", "english")
        with self.assertRaisesRegex(ValueError, "evidence review"):
            workspace.propose(news, "Draft today's news.")
        with self.assertRaisesRegex(ValueError, "10 and 30"):
            workspace.propose(long, "Use a narrative arc.", target_minutes=2)
        plan = workspace.propose(long, "Use a narrative arc.", target_minutes=20)
        workspace.approve(long, plan)
        with patch.object(script_engine, "generate_longform_script", side_effect=RuntimeError("provider secret")) as call:
            with self.assertRaisesRegex(RuntimeError, "Script generation failed") as failure:
                workspace.run(long, plan)
            self.assertNotIn("provider secret", str(failure.exception))
            call.assert_called_once_with("Materials", category="auto", duration_min=18, duration_max=20,
                                         language="english", creative_direction="Use a narrative arc.")
        saved = workspace.get_plan(long, plan)
        self.assertEqual(saved["status"], "failed")
        self.assertIsNone(saved["script"])

    def test_streamlit_propose_approve_and_generate_uses_persisted_plan(self):
        from streamlit.testing.v1 import AppTest

        page = Path(__file__).resolve().parents[1] / "pages" / "1_Projects.py"
        app = AppTest.from_file(str(page)).run()
        next(item for item in app.text_area if item.label == "What should the draft do?").set_value("Use an analogy.")
        next(button for button in app.button if button.label == "Plan script draft").click().run()
        next(button for button in app.button if button.label == "Approve draft plan").click().run()
        with patch.object(script_engine, "generate_shorts_script", return_value={"title": "Analogy"}) as provider:
            next(button for button in app.button if button.label == "Generate script draft").click().run()
        self.assertFalse(app.exception)
        provider.assert_called_once()
        latest, = workspace.list_plans(self.project)
        self.assertEqual(latest["status"], "completed")
