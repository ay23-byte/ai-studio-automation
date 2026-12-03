"""Project briefs and render associations for the local creator workspace."""

from core import db

FORMATS = {"shorts": "General Shorts", "longform": "Long-form and documentary", "news_short": "Daily News Shorts"}
LANGUAGES = ("english", "hindi", "hinglish")


def _brief(title: str, topic: str, language: str) -> tuple[str, str, str]:
    title, topic = title.strip(), topic.strip()
    if not 1 <= len(title) <= 120:
        raise ValueError("Enter a project name between 1 and 120 characters.")
    if not 1 <= len(topic) <= 2000:
        raise ValueError("Enter a topic between 1 and 2,000 characters.")
    if language not in LANGUAGES:
        raise ValueError("Choose a supported narration language.")
    return title, topic, language


def create_project(title: str, topic: str, format: str, language: str) -> int:
    title, topic, language = _brief(title, topic, language)
    if format not in FORMATS:
        raise ValueError("Choose a supported project format.")
    with db.transaction() as conn:
        return conn.execute(
            "INSERT INTO studio_projects (title, topic, format, language) VALUES (?, ?, ?, ?)",
            (title, topic, format, language),
        ).lastrowid


class ProjectConflict(ValueError):
    """A project brief was changed after the client opened it."""


class ProjectNotFound(ValueError):
    """The requested project does not exist."""


def update_project(project_id: int, title: str, topic: str, language: str,
                   *, expected_revision: int | None = None) -> dict:
    title, topic, language = _brief(title, topic, language)
    with db.transaction() as conn:
        revision_filter = " AND revision=?" if expected_revision is not None else ""
        values = (title, topic, language, project_id)
        if expected_revision is not None:
            values += (expected_revision,)
        result = conn.execute(
            "UPDATE studio_projects SET title=?, topic=?, language=?, updated_at=datetime('now'), "
            "revision=revision+1 WHERE id=?" + revision_filter, values,
        )
        row = conn.execute("SELECT * FROM studio_projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ProjectNotFound("Project does not exist.")
        if result.rowcount != 1:
            raise ProjectConflict("The project was updated. Reload the brief and try again.")
        return dict(row)


def get_project(project_id: int) -> dict:
    with db.transaction() as conn:
        row = conn.execute("SELECT * FROM studio_projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ProjectNotFound("Project does not exist.")
        return dict(row)


def list_projects(*, before: int | None = None, limit: int = -1) -> list[dict]:
    with db.transaction() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM studio_projects WHERE (? IS NULL OR id < ?) ORDER BY id DESC LIMIT ?",
            (before, before, limit),
        )]


_JOB_FIELDS = "id, title, status, language, quality_status, created_at, youtube_id"


def list_project_jobs(project_id: int, *, before: int | None = None, limit: int = -1) -> list[dict]:
    with db.transaction() as conn:
        return [dict(row) for row in conn.execute(
            f"""SELECT {_JOB_FIELDS} FROM videos
                WHERE project_id=? AND (? IS NULL OR id < ?) ORDER BY id DESC LIMIT ?""",
            (project_id, before, before, limit),
        )]


def get_project_job(project_id: int, job_id: int) -> dict:
    """Return the job and its persisted checkpoint rows within one project."""
    with db.transaction() as conn:
        conn.execute("BEGIN")
        row = conn.execute(
            f"SELECT {_JOB_FIELDS} FROM videos WHERE project_id=? AND id=?", (project_id, job_id),
        ).fetchone()
        if row is None:
            raise ProjectNotFound("Job does not exist in this project.")
        stages = conn.execute(
            """SELECT stage, status, attempt, started_at, finished_at, duration_seconds
               FROM job_stages WHERE job_id=? ORDER BY started_at, rowid""",
            (job_id,),
        )
        return {**dict(row), "stages": [dict(stage) for stage in stages]}


def attach_job(project_id: int, job_id: int) -> None:
    with db.transaction() as conn:
        # Hold a writer reservation from the first read so concurrent attachments
        # cannot both observe an unassigned job.
        conn.execute("BEGIN IMMEDIATE")
        project = conn.execute("SELECT format FROM studio_projects WHERE id=?", (project_id,)).fetchone()
        job = conn.execute("SELECT format, project_id FROM videos WHERE id=?", (job_id,)).fetchone()
        if project is None or job is None:
            raise ValueError("Project or video job does not exist.")
        if db.normalize_format(job["format"]) != project["format"]:
            raise ValueError("The video job format must match the project format.")
        if job["project_id"] == project_id:
            return
        if job["project_id"] is not None:
            raise ValueError("This video job already belongs to another project.")
        conn.execute("UPDATE videos SET project_id=? WHERE id=?", (project_id, job_id))
