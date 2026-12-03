import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api.app import app
from core import db, projects

TOKEN = "local-test-api-token-never-use-in-production"
BASE = "/api/v1/projects"
BRIEF = {"title": "Quantum Lab", "topic": "Explain superposition", "language": "hinglish"}
CREATE = {**BRIEF, "format": "shorts"}


class ProjectsAPITests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "studio.sqlite"
        self.enterContext(patch.object(db, "DB_PATH", self.path))
        self.enterContext(patch.dict("os.environ", {"AI_STUDIO_API_TOKEN": TOKEN}))
        self.client = self.enterContext(TestClient(app, base_url="http://localhost"))
        self.headers = {"Authorization": f"Bearer {TOKEN}"}
        db.init_db()

    def create(self, title="Quantum Lab"):
        response = self.client.post(BASE, json={**CREATE, "title": title}, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_protects_reads_and_writes_and_unconfigured_api_fails_closed(self):
        self.assertEqual(self.client.get(BASE).status_code, 401)
        self.assertEqual(self.client.post(BASE, json=CREATE).status_code, 401)
        self.assertEqual(self.client.get(BASE, headers={"Authorization": "Bearer incorrect"}).status_code, 401)
        with patch.dict("os.environ", {"AI_STUDIO_API_TOKEN": ""}):
            self.assertEqual(self.client.get(BASE, headers=self.headers).status_code, 503)
        self.assertEqual(projects.list_projects(), [])

    def test_create_get_paginate_and_validate(self):
        first, second = self.create(), self.create("Electromagnetism")
        page = self.client.get(BASE, params={"limit": 1}, headers=self.headers).json()
        self.assertEqual(page, {"items": [second], "next_cursor": second["id"]})
        page = self.client.get(BASE, params={"before": second["id"], "limit": 1}, headers=self.headers).json()
        self.assertEqual(page, {"items": [first], "next_cursor": None})
        self.assertEqual(self.client.get(f'{BASE}/{first["id"]}', headers=self.headers).json(), first)
        invalid = self.client.post(BASE, json={**CREATE, "title": " ", "token": "echo-test"}, headers=self.headers)
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("echo-test", invalid.text)
        self.assertEqual(self.client.get(BASE, params={"limit": 500}, headers=self.headers).status_code, 422)

    def test_edit_rejects_stale_revision_without_overwriting(self):
        project = self.create()
        url = f'{BASE}/{project["id"]}'
        patch_body = {**BRIEF, "title": "Revised project", "expected_revision": 1}
        saved = self.client.patch(url, json=patch_body, headers=self.headers)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 2)
        stale = self.client.patch(url, json={**patch_body, "title": "Stale change"}, headers=self.headers)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.client.get(url, headers=self.headers).json()["title"], "Revised project")

    def test_job_view_scopes_membership_and_omits_internal_checkpoint_fields(self):
        first, other = self.create(), self.create("Second")
        job = db.save_video("Short", "shorts", "hinglish", "physics", {"secret": "hidden-script"})
        db.update_video(job, video_path="/private/render.mp4")
        projects.attach_job(first["id"], job)
        db.record_stage(job, "render", "running", attempt=2, detail={"path": "/private/log"})
        project_url = f'{BASE}/{first["id"]}/jobs'
        self.assertEqual(self.client.get(project_url, headers=self.headers).json()["items"][0]["id"], job)
        response = self.client.get(f"{project_url}/{job}", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["stages"][0]["attempt"], 2)
        self.assertNotIn("/private/", response.text)
        self.assertNotIn("hidden-script", response.text)
        self.assertEqual(self.client.get(f'{BASE}/{other["id"]}/jobs/{job}', headers=self.headers).status_code, 404)

    def test_v4_migration_preserves_existing_briefs_and_starts_revision_at_one(self):
        project = self.create()
        with db.transaction() as conn:
            conn.execute("ALTER TABLE studio_projects DROP COLUMN revision")
            conn.execute("UPDATE schema_meta SET value='4' WHERE key='schema_version'")
        db.init_db()
        self.assertEqual(projects.get_project(project["id"]), project)
        backup, = self.path.parent.glob("backups/*.sqlite")
        with closing(sqlite3.connect(backup)) as conn:
            self.assertEqual(conn.execute("SELECT title FROM studio_projects").fetchone()[0], project["title"])
