import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from core import db, projects

PAGE = Path(__file__).resolve().parents[1] / "pages" / "1_Projects.py"


class ProjectTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "studio.sqlite"
        self.enterContext(patch.object(db, "DB_PATH", self.path))
        db.init_db()

    def create(self, title="Quantum physics"):
        return projects.create_project(title, "Explain quantum superposition", "shorts", "hinglish")

    def test_create_and_edit_persist_across_connections(self):
        project = self.create()
        projects.update_project(project, " Lab notes ", " A revised topic ", "english")
        row, = projects.list_projects()
        self.assertEqual((row["id"], row["title"], row["topic"], row["format"], row["language"]),
                         (project, "Lab notes", "A revised topic", "shorts", "english"))
        with self.assertRaisesRegex(ValueError, "project name"):
            self.create(" ")
        with self.assertRaisesRegex(ValueError, "does not exist"):
            projects.update_project(project + 1, "Missing", "A topic", "english")

    def test_attach_job_validates_format_and_cannot_move_existing_job(self):
        project, other = self.create(), self.create("Another brief")
        job = db.save_video("Short", "shorts", "hinglish", "physics", {})
        incompatible = db.save_video("Documentary", "longform", "english", "physics", {})
        with self.assertRaisesRegex(ValueError, "format"):
            projects.attach_job(project, incompatible)
        with self.assertRaisesRegex(ValueError, "does not exist"):
            projects.attach_job(project, incompatible + 1)
        projects.attach_job(project, job)
        projects.attach_job(project, job)
        with self.assertRaisesRegex(ValueError, "already belongs"):
            projects.attach_job(other, job)
        self.assertEqual([row["id"] for row in projects.list_project_jobs(project)], [job])
        self.assertEqual(projects.list_project_jobs(other), [])

    def test_concurrent_attachment_has_one_owner(self):
        choices = self.create(), self.create("Second project")
        job = db.save_video("Short", "shorts", "hinglish", "physics", {})

        def attach(project_id):
            try:
                projects.attach_job(project_id, job)
            except ValueError as exc:
                return str(exc)
            return project_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attach, choices))
        self.assertIn(db.get_video(job)["project_id"], choices)
        self.assertEqual(sum(result in choices for result in results), 1)
        self.assertIn("This video job already belongs to another project.", results)

    def test_v3_migration_backs_up_and_preserves_published_jobs(self):
        job = db.save_video("Existing video", "shorts", "english", "physics", {})
        db.update_video(job, youtube_id="uploaded_video", status="uploaded", privacy_status="private")
        with db.transaction() as conn:
            conn.execute("DROP INDEX idx_videos_project")
            conn.execute("ALTER TABLE videos DROP COLUMN project_id")
            conn.execute("DROP TABLE studio_projects")
            conn.execute("UPDATE schema_meta SET value='3' WHERE key='schema_version'")
        db.init_db()
        current = db.get_video(job)
        self.assertEqual(current["youtube_id"], "uploaded_video")
        self.assertEqual(current["privacy_status"], "private")
        self.assertIsNone(current["project_id"])
        backup, = self.path.parent.glob("backups/*.sqlite")
        with closing(sqlite3.connect(backup)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("SELECT youtube_id FROM videos WHERE id=?", (job,)).fetchone()[0],
                             "uploaded_video")

    def test_projects_page_creates_edits_and_attaches_to_real_database(self):
        from streamlit.testing.v1 import AppTest

        job = db.save_video("Short", "shorts", "hinglish", "physics", {})
        app = AppTest.from_file(str(PAGE)).run()
        self.assertFalse(app.exception)
        app.text_input[0].set_value("Quantum Lab")
        app.text_area[0].set_value("Explain superposition")
        app.button[0].click().run()
        self.assertFalse(app.exception)
        project, = projects.list_projects()
        app.text_input[1].set_value("Quantum Lab Revised")
        app.button[1].click().run()
        self.assertFalse(app.exception)
        app.number_input[0].set_value(job)
        app.button[2].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(projects.list_projects()[0]["title"], "Quantum Lab Revised")
        self.assertEqual(projects.list_project_jobs(project["id"])[0]["id"], job)
