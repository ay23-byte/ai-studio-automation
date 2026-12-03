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


def update_project(project_id: int, title: str, topic: str, language: str) -> None:
    title, topic, language = _brief(title, topic, language)
    with db.transaction() as conn:
        result = conn.execute(
            "UPDATE studio_projects SET title=?, topic=?, language=?, updated_at=datetime('now') WHERE id=?",
            (title, topic, language, project_id),
        )
        if result.rowcount != 1:
            raise ValueError("Project does not exist.")


def list_projects() -> list[dict]:
    with db.transaction() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM studio_projects ORDER BY id DESC")]


def list_project_jobs(project_id: int) -> list[dict]:
    with db.transaction() as conn:
        return [dict(row) for row in conn.execute(
            """SELECT id, title, status, language, quality_status, created_at, youtube_id
               FROM videos WHERE project_id=? ORDER BY id DESC""",
            (project_id,),
        )]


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
