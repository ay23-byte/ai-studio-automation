"""Persistent project briefs in the existing creator dashboard."""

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
