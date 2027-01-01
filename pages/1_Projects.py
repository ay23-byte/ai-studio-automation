"""Persistent project briefs in the existing creator dashboard."""

import json

import streamlit as st

from core import projects

st.set_page_config(page_title="Projects · AI Studio", layout="wide")
st.title("Projects")
st.caption("Keep a production brief and its video jobs together.")

if message := st.session_state.pop("project_notice", ""):
    st.success(message)
if message := st.session_state.pop("project_warning", ""):
    st.warning(message)

with st.expander("Create project", expanded=not projects.list_projects()):
    with st.form("new_project", clear_on_submit=True):
        title = st.text_input("Project name", max_chars=120)
        topic = st.text_area("Topic or creative brief", max_chars=2000)
        format_column, language_column = st.columns(2)
        format_id = format_column.selectbox("Format", list(projects.FORMATS), format_func=projects.FORMATS.get)
        language = language_column.selectbox("Narration language", projects.LANGUAGES, index=2, format_func=str.title)
        if st.form_submit_button("Create project", type="primary"):
            try:
                project_id = projects.create_project(title, topic, format_id, language)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state["active_project"] = project_id
                st.session_state["project_notice"] = "Project created."
                st.rerun()

records = {project["id"]: project for project in projects.list_projects()}
if not records:
    st.info("Create a project to organize your first production.")
    st.stop()

project_id = st.selectbox(
    "Open project", list(records), key="active_project",
    format_func=lambda value: f'{records[value]["title"]} · #{value}',
)
project = records[project_id]
st.subheader(project["title"])
st.caption(projects.FORMATS[project["format"]])

revision_key = f"project_revision_{project_id}"
revision = st.session_state.setdefault(revision_key, project["revision"])
with st.form(f"edit_project_{project_id}_{revision}"):
    title = st.text_input("Project name", project["title"], max_chars=120)
    topic = st.text_area("Topic or creative brief", project["topic"], max_chars=2000)
    language = st.selectbox(
        "Narration language", projects.LANGUAGES,
        index=projects.LANGUAGES.index(project["language"]), format_func=str.title,
    )
    if st.form_submit_button("Save brief"):
        try:
            updated = projects.update_project(project_id, title, topic, language, expected_revision=revision)
        except projects.ProjectConflict as exc:
            st.session_state.pop(revision_key, None)
            st.session_state["project_warning"] = str(exc)
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.session_state[revision_key] = updated["revision"]
            st.session_state["project_notice"] = "Brief saved."
            st.rerun()

st.subheader("Production jobs")
jobs = projects.list_project_jobs(project_id)
if jobs:
    total, published, remaining = st.columns(3)
    uploaded = sum(bool(job["youtube_id"]) for job in jobs)
    total.metric("Attached jobs", len(jobs))
    published.metric("With YouTube ID", uploaded)
    remaining.metric("Without YouTube ID", len(jobs) - uploaded)
    st.dataframe(jobs, hide_index=True, column_order=[
        "id", "title", "status", "language", "quality_status", "created_at", "youtube_id",
    ])
else:
    st.info("No jobs attached. Find a Job ID in the Video library and review tab, then attach it here.")

with st.form(f"attach_job_{project_id}", clear_on_submit=True):
    job_id = st.number_input("Job ID", min_value=1, max_value=2147483647, step=1)
    if st.form_submit_button("Attach existing job"):
        try:
            projects.attach_job(project_id, int(job_id))
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.session_state["project_notice"] = "Job attached."
            st.rerun()


if jobs:
    st.subheader("Job progress")
    job_labels = {job["id"]: f'{job["title"] or "Untitled"} · #{job["id"]}' for job in jobs}
    selected_job = st.selectbox("Inspect a job", list(job_labels), format_func=job_labels.get,
                                key=f"inspect_job_{project_id}")
    st.button("Refresh job status", key=f"refresh_job_{project_id}")
    job = projects.get_project_job(project_id, selected_job)
    st.write("Status", job["status"] or "Unknown")
    if job["stages"]:
        st.dataframe(job["stages"], hide_index=True)
    else:
        st.info("This job has no recorded stages.")


st.subheader("AI workspace")
if project["format"] == "news_short":
    st.info("Daily news drafts use the existing source and evidence review workflow.")
else:
    from core import workspace

    with st.form(f"propose_plan_{project_id}", clear_on_submit=True):
        request = st.text_area("What should the draft do?", max_chars=1200,
                               placeholder="Explain the concept with an everyday example.")
        runtime = None
        if project["format"] == "longform":
            runtime = st.number_input("Target runtime in minutes", min_value=10, max_value=30, value=20, step=1)
        if st.form_submit_button("Plan script draft"):
            try:
                new_plan = workspace.propose(project_id, request, target_minutes=runtime)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state[f"active_plan_{project_id}"] = new_plan
                st.rerun()

    history = workspace.list_plans(project_id)
    if history:
        labels = {item["id"]: f"#{item['id']} · {item['status'].title()}" for item in history}
        plan_id = st.selectbox("Plan history", list(labels), format_func=labels.get, key=f"active_plan_{project_id}")
        plan = workspace.get_plan(project_id, plan_id)
        with st.chat_message("user"):
            st.text(plan["request"])
        with st.chat_message("assistant"):
            st.write("Draft a script with the existing editorial checks.")
            st.text(f'{plan["topic"]}\nNarration language: {plan["language"].title()}')
            if plan["target_minutes"]:
                st.text(f'Target runtime: {plan["target_minutes"]} minutes')
            st.caption("Generation uses configured text providers and may use their quota. The result is a saved JSON draft.")
        stale = plan["project_revision"] != project["revision"]
        if stale and plan["status"] in {"proposed", "approved"}:
            st.warning("The project brief changed. Create a fresh plan before generation.")
        if plan["status"] in {"proposed", "approved"}:
            action, cancel_action = st.columns(2)
            try:
                if plan["status"] == "proposed":
                    if action.button("Approve draft plan", key=f"approve_{plan_id}", disabled=stale):
                        workspace.approve(project_id, plan_id)
                        st.rerun()
                elif action.button("Generate script draft", key=f"run_{plan_id}", disabled=stale):
                    with st.spinner("The script service is generating and checking the draft…"):
                        workspace.run(project_id, plan_id)
                    st.rerun()
                if cancel_action.button("Cancel plan", key=f"cancel_{plan_id}"):
                    workspace.cancel(project_id, plan_id)
                    st.rerun()
            except (ValueError, RuntimeError) as exc:
                st.session_state["project_warning"] = str(exc)
                st.rerun()
        if plan["status"] == "failed":
            st.warning("Script generation failed. Check the provider, then create a new plan to retry.")
        if plan["status"] == "running":
            st.info("Generation started. Refresh to read the saved status.")
            st.button("Refresh plan", key=f"refresh_plan_{plan_id}")
        if plan["script"] is not None:
            st.download_button("Download script draft", json.dumps(plan["script"], ensure_ascii=False, indent=2),
                               file_name=f"project-{project_id}-draft-{plan_id}.json",
                               mime="application/json", key=f"download_{plan_id}")
            with st.expander("Preview script"):
                st.json(plan["script"])
        with st.expander("Plan activity"):
            st.dataframe(plan["events"], hide_index=True)
    else:
        st.info("Enter a request to save your first plan.")
