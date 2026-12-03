"""Approved, project-scoped AI workspace actions in the local operator session."""

import json

from core import db, projects


def _draft_script(plan: dict) -> dict:
    from core import script_engine

    if plan["format"] == "shorts":
        return script_engine.generate_shorts_script(
            plan["topic"], category="general", language=plan["language"], creative_direction=plan["request"],
        )
    minutes = plan["target_minutes"]
    return script_engine.generate_longform_script(
        plan["topic"], category="auto", duration_min=minutes - 2, duration_max=minutes,
        language=plan["language"], creative_direction=plan["request"],
    )


_OPERATIONS = {"draft_script": _draft_script}


class PlanConflict(ValueError):
    """The plan cannot transition from its current state or project revision."""


def _plan(conn, project_id: int, plan_id: int) -> dict:
    row = conn.execute("SELECT * FROM project_plans WHERE project_id=? AND id=?", (project_id, plan_id)).fetchone()
    if row is None:
        raise projects.ProjectNotFound("Plan does not exist in this project.")
    return dict(row)


def _audit(conn, plan_id: int, status: str, actor: str) -> None:
    conn.execute("INSERT INTO project_plan_events (plan_id, status, actor) VALUES (?, ?, ?)",
                 (plan_id, status, actor))


def propose(project_id: int, request: str, *, target_minutes: int | None = None) -> int:
    request = request.strip()
    if not 1 <= len(request) <= 1200:
        raise ValueError("Enter a request between 1 and 1,200 characters.")
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        project = conn.execute("SELECT * FROM studio_projects WHERE id=?", (project_id,)).fetchone()
        if project is None:
            raise projects.ProjectNotFound("Project does not exist.")
        if project["format"] == "news_short":
            raise ValueError("Daily news drafting still requires the existing evidence review workflow.")
        if project["format"] == "longform":
            if type(target_minutes) is not int or not 10 <= target_minutes <= 30:
                raise ValueError("Choose a documentary runtime between 10 and 30 minutes.")
        elif target_minutes is not None:
            raise ValueError("The Shorts script engine uses a fixed short-form duration.")

        result = conn.execute(
            """INSERT INTO project_plans (project_id, project_revision, request, topic, format, language,
                                          target_minutes, operation, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'draft_script', 'proposed')""",
            (project_id, project["revision"], request, project["topic"], project["format"],
             project["language"], target_minutes),
        )
        _audit(conn, result.lastrowid, "proposed", "operator")
        return result.lastrowid


def list_plans(project_id: int) -> list[dict]:
    with db.transaction() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT id, status, created_at FROM project_plans WHERE project_id=? ORDER BY id DESC LIMIT 50",
            (project_id,),
        )]


def get_plan(project_id: int, plan_id: int) -> dict:
    with db.transaction() as conn:
        conn.execute("BEGIN")
        plan = _plan(conn, project_id, plan_id)
        plan["events"] = [dict(row) for row in conn.execute(
            "SELECT status, actor, created_at FROM project_plan_events WHERE plan_id=? ORDER BY id", (plan_id,),
        )]
        result = plan.pop("result_json")
        plan["script"] = json.loads(result) if result is not None else None
        return plan


def _transition(project_id: int, plan_id: int, allowed: tuple[str, ...], status: str,
                *, check_revision: bool, actor: str = "operator", result: str | None = None) -> dict:
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        plan = _plan(conn, project_id, plan_id)
        if plan["status"] not in allowed:
            raise PlanConflict(f"Cannot move a {plan['status']} plan to {status}.")
        if check_revision:
            revision = conn.execute("SELECT revision FROM studio_projects WHERE id=?", (project_id,)).fetchone()[0]
            if plan["project_revision"] != revision:
                raise PlanConflict("The project brief changed. Create a plan from its current revision.")
        conn.execute("UPDATE project_plans SET status=?, result_json=? WHERE id=?", (status, result, plan_id))
        _audit(conn, plan_id, status, actor)
        return plan


def approve(project_id: int, plan_id: int) -> None:
    _transition(project_id, plan_id, ("proposed",), "approved", check_revision=True)


def cancel(project_id: int, plan_id: int) -> None:
    _transition(project_id, plan_id, ("proposed", "approved"), "cancelled", check_revision=False)


def run(project_id: int, plan_id: int) -> dict:
    plan = _transition(project_id, plan_id, ("approved",), "running", check_revision=True)
    try:
        script = _OPERATIONS[plan["operation"]](plan)
        if not isinstance(script, dict):
            raise TypeError("The script service must return an object.")
        result = json.dumps(script, ensure_ascii=False)
    except Exception as exc:
        _transition(project_id, plan_id, ("running",), "failed", check_revision=False, actor="workspace")
        raise RuntimeError("Script generation failed. Check the configured provider and create a new plan to retry.") from exc
    _transition(project_id, plan_id, ("running",), "completed", check_revision=False, actor="workspace", result=result)
    return script
