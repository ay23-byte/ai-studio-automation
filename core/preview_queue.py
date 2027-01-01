"""Durable SQLite queue for local timeline previews."""

import os
import time
from pathlib import Path
from uuid import uuid4

from core import db, projects, timeline, timeline_preview

# Each renderer checkpoint precedes at most one 180-second encode and one 120-second probe.
# Renew immediately before the probe so a single media command fits inside the lease.
LEASE_SECONDS = 300
MAX_ATTEMPTS = 3


class LeaseLost(RuntimeError):
    """This worker may no longer publish or update the job."""


def _event(conn, job_id: int, status: str, message: str) -> None:
    conn.execute("INSERT INTO preview_job_events(job_id,status,message) VALUES (?,?,?)", (job_id, status, message))


def enqueue(project_id: int, timeline_id: int) -> int:
    timeline.get_version(project_id, timeline_id)
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT id FROM preview_jobs WHERE timeline_id=? AND status IN ('queued','running')",
            (timeline_id,),
        ).fetchone()
        if active:
            return active["id"]
        job_id = conn.execute(
            "INSERT INTO preview_jobs(timeline_id,status,message) VALUES (?,'queued','Waiting for a preview worker')",
            (timeline_id,),
        ).lastrowid
        _event(conn, job_id, "queued", "Preview queued")
        return job_id


def latest(project_id: int, timeline_id: int) -> dict | None:
    timeline.get_version(project_id, timeline_id)
    with db.transaction() as conn:
        row = conn.execute(
            """SELECT id,status,attempts,cancel_requested,message FROM preview_jobs
               WHERE timeline_id=? ORDER BY id DESC LIMIT 1""",
            (timeline_id,),
        ).fetchone()
        if row is None:
            return None
        events = conn.execute(
            "SELECT status,message,created_at FROM preview_job_events WHERE job_id=? ORDER BY id",
            (row["id"],),
        )
        return {**dict(row), "events": [dict(event) for event in events]}


def cancel(project_id: int, job_id: int) -> None:
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute(
            """SELECT j.status,j.cancel_requested FROM preview_jobs AS j
               JOIN timeline_versions AS t ON t.id=j.timeline_id WHERE t.project_id=? AND j.id=?""",
            (project_id, job_id),
        ).fetchone()
        if job is None:
            raise projects.ProjectNotFound("Preview job does not exist in this project.")
        if job["status"] == "queued":
            _close(conn, job_id, "cancelled", "Cancelled before rendering")
        elif job["status"] == "running" and not job["cancel_requested"]:
            conn.execute("UPDATE preview_jobs SET cancel_requested=1 WHERE id=?", (job_id,))
            _event(conn, job_id, "running", "Cancellation requested")


def _close(conn, job_id: int, status: str, message: str) -> None:
    conn.execute(
        "UPDATE preview_jobs SET status=?,message=?,lease_token=NULL,lease_until=NULL WHERE id=?",
        (status, message, job_id),
    )
    _event(conn, job_id, status, message)


def claim() -> dict | None:
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = time.time()
        expired = conn.execute(
            "SELECT id,attempts,cancel_requested FROM preview_jobs WHERE status='running' AND lease_until<=?", (now,),
        ).fetchall()
        for job in expired:
            if job["cancel_requested"]:
                _close(conn, job["id"], "cancelled", "Cancelled after the worker stopped")
            elif job["attempts"] >= MAX_ATTEMPTS:
                _close(conn, job["id"], "failed", "Worker interrupted too many times")
            else:
                _close(conn, job["id"], "queued", "Worker interrupted. Resuming from cached visual segments")
        job = conn.execute(
            """SELECT j.id,j.timeline_id,t.project_id FROM preview_jobs AS j
               JOIN timeline_versions AS t ON t.id=j.timeline_id
               WHERE j.status='queued' AND NOT EXISTS (
                   SELECT 1 FROM preview_jobs AS running
                   JOIN timeline_versions AS active ON active.id=running.timeline_id
                   WHERE active.project_id=t.project_id AND running.status='running'
               )
               ORDER BY j.id LIMIT 1"""
        ).fetchone()
        if job is None:
            return None
        token = uuid4().hex
        conn.execute(
            """UPDATE preview_jobs SET status='running', attempts=attempts+1,
               lease_token=?, lease_until=?, message='Preparing timeline preview' WHERE id=?""",
            (token, now + LEASE_SECONDS, job["id"]),
        )
        _event(conn, job["id"], "running", "Worker claimed preview")
        return {**dict(job), "token": token}


def _update(job: dict, *, message: str, error: bool = False, publish: tuple[Path, Path] | None = None) -> None:
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = time.time()
        row = conn.execute(
            """SELECT cancel_requested FROM preview_jobs WHERE id=? AND status='running'
               AND lease_token=? AND lease_until>?""",
            (job["id"], job["token"], now),
        ).fetchone()
        if row is None:
            raise LeaseLost("Preview lease is no longer active.")
        if row["cancel_requested"]:
            _close(conn, job["id"], "cancelled", "Cancelled at a render checkpoint")
        elif publish:
            os.replace(*publish)
            _close(conn, job["id"], "completed", message)
        elif error:
            _close(conn, job["id"], "failed", message)
        else:
            conn.execute("UPDATE preview_jobs SET lease_until=?,message=? WHERE id=?",
                         (now + LEASE_SECONDS, message, job["id"]))
            _event(conn, job["id"], "running", message)
    if row["cancel_requested"]:
        raise LeaseLost("Preview cancelled.")


def run_one() -> int | None:
    job = claim()
    if job is None:
        return None
    try:
        timeline_preview.render_preview(
            job["project_id"], job["timeline_id"],
            checkpoint=lambda message: _update(job, message=message),
            publish=lambda draft, output: _update(job, message="Preview checked and ready", publish=(draft, output)),
        )
    except LeaseLost:
        pass
    except Exception:
        try:
            _update(job, message="Preview render failed. Check the source media and FFmpeg configuration.", error=True)
        except LeaseLost:
            pass
    return job["id"]
