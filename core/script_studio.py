"""Project-scoped draft versions, storyboard edits and revision-specific evidence reviews."""

import json

from core import db, projects, research_verification


class RevisionConflict(ValueError):
    """The selected draft is no longer the latest version."""


def list_completed_plans(project_id: int) -> list[dict]:
    with db.transaction() as conn:
        return [dict(row) for row in conn.execute(
            """SELECT id, topic, format, language FROM project_plans
               WHERE project_id=? AND status='completed' ORDER BY id DESC""", (project_id,),
        )]


def _completed_plan(conn, project_id: int, plan_id: int):
    row = conn.execute(
        "SELECT * FROM project_plans WHERE project_id=? AND id=? AND status='completed'",
        (project_id, plan_id),
    ).fetchone()
    if row is None:
        raise projects.ProjectNotFound("Completed script plan does not exist in this project.")
    return row


def _revision(conn, project_id: int, revision_id: int) -> dict:
    row = conn.execute(
        """SELECT r.*, p.format, p.language, p.target_minutes FROM script_revisions AS r
           JOIN project_plans AS p ON p.id=r.plan_id WHERE r.id=? AND p.project_id=?""",
        (revision_id, project_id),
    ).fetchone()
    if row is None:
        raise projects.ProjectNotFound("Script version does not exist in this project.")
    revision = dict(row)
    revision["script"] = json.loads(revision.pop("script_json"))
    return revision


def _encode_script(script: dict, format: str) -> str:
    if not isinstance(script, dict) or not isinstance(script.get("title"), str) or not script["title"].strip():
        raise ValueError("The draft needs a title and a script object.")
    units_key, spoken_key = ("sections", "narration") if format == "longform" else ("scenes", "say")
    units = script.get(units_key)
    if (not isinstance(units, list) or not 1 <= len(units) <= 100
            or any(not isinstance(unit, dict) or not isinstance(unit.get(spoken_key), str) for unit in units)):
        raise ValueError(f"The draft needs 1–100 {units_key} with text in each {spoken_key} field.")
    for key, list_field in (("sources", "supports"), ("claims", "source_ids"), ("research_sources", None)):
        rows = script.get(key, [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f"{key} must be a list of objects.")
        if list_field and any(row.get(list_field) is not None and not isinstance(row[list_field], list) for row in rows):
            raise ValueError(f"{key} entries must use a list for {list_field}.")
    try:
        payload = json.dumps(script, ensure_ascii=False, allow_nan=False)
        size = len(payload.encode("utf-8"))
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("The draft must contain valid JSON values.") from exc
    if size > 1_000_000:
        raise ValueError("The draft exceeds the 1 MB size limit.")
    return payload


def import_plan(project_id: int, plan_id: int) -> int:
    """Copy the completed workspace draft into version 1 once."""
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        plan = _completed_plan(conn, project_id, plan_id)
        row = conn.execute("SELECT id FROM script_revisions WHERE plan_id=? AND version=1", (plan_id,)).fetchone()
        if row:
            return row["id"]
        payload = _encode_script(json.loads(plan["result_json"] or "null"), plan["format"])
        return conn.execute(
            "INSERT INTO script_revisions (plan_id, version, script_json) VALUES (?, 1, ?)", (plan_id, payload),
        ).lastrowid


def list_revisions(project_id: int, plan_id: int) -> list[dict]:
    with db.transaction() as conn:
        _completed_plan(conn, project_id, plan_id)
        return [dict(row) for row in conn.execute(
            "SELECT id, version, created_at FROM script_revisions WHERE plan_id=? ORDER BY version DESC", (plan_id,),
        )]


def get_revision(project_id: int, revision_id: int) -> dict:
    with db.transaction() as conn:
        return _revision(conn, project_id, revision_id)


def save_revision(project_id: int, base_id: int, script: dict) -> int:
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        base = _revision(conn, project_id, base_id)
        latest = conn.execute("SELECT MAX(version) FROM script_revisions WHERE plan_id=?", (base["plan_id"],)).fetchone()[0]
        if latest != base["version"]:
            raise RevisionConflict("A newer script version exists. Open it before editing.")
        # Generated QA, source verification and release attestations are tied to older content.
        if not isinstance(script, dict):
            raise ValueError("The draft must be a JSON object.")
        script = {**script, "format": base["format"], "language": base["language"]}
        if base["format"] == "longform":
            from core.claim_integrity import claim_ledger_diff, reconcile_claim_ids
            previous = base["script"]
            script, id_changes = reconcile_claim_ids(script, previous)
            # Derive history from the saved version, not from editable input.
            # Prior versions remain immutable in script_revisions; removals are
            # explicitly recorded rather than disappearing from the audit trail.
            prior = previous.get("claim_revision_history")
            history = list(prior) if isinstance(prior, list) else []
            history.append({"base_revision_id": base_id, "base_version": base["version"],
                            "ledger_diff": claim_ledger_diff(previous, script),
                            "id_changes": id_changes})
            script["claim_revision_history"] = history
            if isinstance(previous.get("claim_repair_audit"), list):
                script["claim_repair_audit"] = previous["claim_repair_audit"]
        for key in ("content_qa", "runtime_validation", "editorial_validation", "narration_word_count",
                    "estimated_narration_minutes", "research_verification", "fact_check_complete",
                    "storyboard_completion", "research_quality", "language_quality", "claim_integrity",
                    "production_package"):
            script.pop(key, None)
        payload = _encode_script(script, base["format"])
        return conn.execute(
            "INSERT INTO script_revisions (plan_id, version, script_json) VALUES (?, ?, ?)",
            (base["plan_id"], latest + 1, payload),
        ).lastrowid


def check_draft(revision: dict) -> dict:
    """Re-run editorial checks on the opened version without mutating it."""
    from core.content_qa import validate_shorts_script
    from core.documentary_editorial_engine import validate_documentary_script
    from core.script_engine import (
        longform_target_wpm, validate_longform_language, validate_longform_research_quality,
        validate_longform_runtime, validate_longform_storyboard,
    )

    script, language = revision["script"], revision["language"]
    if revision["format"] == "shorts":
        return validate_shorts_script(script, language)

    issues = []
    target = revision["target_minutes"] or 20
    for check in (validate_longform_storyboard, validate_longform_research_quality,
                  lambda draft: validate_longform_language(draft, language),
                  lambda draft: validate_documentary_script(draft, duration_min=target - 2, duration_max=target),
                  lambda draft: validate_longform_runtime(
                      draft, target, minimum_fraction=0.95, words_per_minute=longform_target_wpm(),
                  )):
        try:
            check(dict(script))
        except (ValueError, TypeError) as exc:
            issues.append(str(exc))
    return {"status": "FAIL" if issues else "PASS", "issues": issues, "warnings": []}


def evidence_dossier(project_id: int, revision_id: int) -> dict:
    with db.transaction() as conn:
        conn.execute("BEGIN")
        revision = _revision(conn, project_id, revision_id)
        rows = conn.execute(
            "SELECT kind, item_id, status, notes, reviewed_at FROM script_reviews WHERE revision_id=?",
            (revision_id,),
        )
        decisions = {(r["kind"], r["item_id"]): dict(r) for r in rows}
    script = revision["script"]
    report = research_verification.build_research_verification_report(script, script.get("research_sources"))
    for kind in ("sources", "claims"):
        for row in report[kind]:
            row["review"] = decisions.get((kind, row[f"{kind[:-1]}_id"]))
    return report


def save_review(project_id: int, revision_id: int, kind: str, item_id: str, status: str, notes: str) -> None:
    states = {"sources": research_verification.SOURCE_STATES, "claims": research_verification.CLAIM_STATES}
    notes = notes.strip()
    if status not in states.get(kind, set()) or not 5 <= len(notes) <= 2000:
        raise ValueError("Choose a valid review decision and write 5–2,000 characters of notes.")
    dossier = evidence_dossier(project_id, revision_id)
    key = f"{kind[:-1]}_id"
    item = next((row for row in dossier[kind] if row[key] == item_id), None)
    if item is None:
        raise ValueError("Evidence item does not exist in this script version.")
    if kind == "sources" and status == "reviewed" and not (item["url_valid"] and item["metadata_complete"]):
        raise ValueError("A reviewed source needs a valid link, title and publisher.")
    if kind == "claims" and status == "verified" and item["traceability_status"] != "source_linked_pending_human_review":
        raise ValueError("A verified claim needs linked source IDs and an evidence note.")
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if kind == "claims" and status == "verified":
            reviewed = {row[0] for row in conn.execute(
                "SELECT item_id FROM script_reviews WHERE revision_id=? AND kind='sources' AND status='reviewed'",
                (revision_id,),
            )}
            if not reviewed.issuperset(item["valid_source_ids"]):
                raise ValueError("Review each linked source before verifying the claim.")
        conn.execute(
            """INSERT INTO script_reviews (revision_id, kind, item_id, status, notes) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(revision_id, kind, item_id) DO UPDATE SET status=excluded.status,
               notes=excluded.notes, reviewed_at=datetime('now')""",
            (revision_id, kind, item_id, status, notes),
        )
        if kind == "sources" and status != "reviewed":
            for claim in dossier["claims"]:
                if item_id in claim["valid_source_ids"]:
                    conn.execute(
                        """UPDATE script_reviews SET status='pending', reviewed_at=datetime('now')
                           WHERE revision_id=? AND kind='claims' AND item_id=? AND status='verified'""",
                        (revision_id, claim["claim_id"]),
                    )
