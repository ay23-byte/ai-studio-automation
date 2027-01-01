"""Edit completed project drafts and review their evidence."""

import json

import streamlit as st

from core import projects, research_verification, script_studio

st.set_page_config(page_title="Script Studio · AI Studio", layout="wide")
st.title("Script Studio")

if message := st.session_state.pop("studio_notice", ""):
    st.success(message)

project_labels = {row["id"]: f'{row["title"]} · #{row["id"]}' for row in projects.list_projects()}
if not project_labels:
    st.info("Create a brief in Projects to start a script.")
    st.stop()

project_id = st.selectbox("Project", list(project_labels), format_func=project_labels.get)
completed = script_studio.list_completed_plans(project_id)
if not completed:
    st.info("Generate an approved script draft in the project's AI workspace.")
    st.stop()

plan_labels = {row["id"]: f'#{row["id"]} · {row["topic"]}' for row in completed}
plan_id = st.selectbox("Completed draft", list(plan_labels), format_func=plan_labels.get)
versions = script_studio.list_revisions(project_id, plan_id)
if not versions:
    if st.button("Import draft", type="primary"):
        try:
            script_studio.import_plan(project_id, plan_id)
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.rerun()
    st.stop()

labels = {row["id"]: f'Version {row["version"]}' for row in versions}
selector_key = f"studio_version_{plan_id}"
if saved := st.session_state.pop(f"studio_saved_{plan_id}", None):
    st.session_state[selector_key] = saved
revision_id = st.selectbox("Script version", list(labels), format_func=labels.get, key=selector_key)
revision = script_studio.get_revision(project_id, revision_id)
script = revision["script"]
editable = revision_id == versions[0]["id"]
st.subheader(script["title"])
st.caption("Draft edits and evidence reviews belong to this version.")
check = script_studio.check_draft(revision)
st.write(f'Editorial checks · {check["status"]}')
for issue in check["issues"]:
    st.warning(issue)
for note in check["warnings"]:
    st.caption(note)

documentary = revision["format"] == "longform"
units_key, narration_key = ("sections", "narration") if documentary else ("scenes", "say")
units = script[units_key]
unit_name = "Chapter" if documentary else "Scene"
label_key = "title" if documentary else "label"

script_tab, storyboard_tab, evidence_tab = st.tabs(["Script", "Storyboard", "Evidence dossier"])

with script_tab:
    blocks = [(f"{unit_name} {number} · {unit.get(label_key) or 'Untitled'}", unit[narration_key])
              for number, unit in enumerate(units, 1)]
    st.download_button(
        "Download draft JSON", json.dumps(script, ensure_ascii=False, indent=2),
        mime="application/json", file_name=f"script-{plan_id}-v{revision['version']}.json",
    )
    text_export = "\n\n".join([script["title"], *(f"{heading}\n{narration}" for heading, narration in blocks)])
    markdown = "\n\n".join([f'# {script["title"]}', *(f"## {heading}\n\n{narration}" for heading, narration in blocks)])
    text_col, markdown_col = st.columns(2)
    text_col.download_button("Download narration text", text_export, mime="text/plain",
                             file_name=f"script-{plan_id}-v{revision['version']}.txt")
    markdown_col.download_button("Download script Markdown", markdown, mime="text/markdown",
                                 file_name=f"script-{plan_id}-v{revision['version']}.md")
    st.caption("Edit source records in sources and connect claims through source_ids.")
    with st.form(f"advanced_draft_{revision_id}"):
        raw = st.text_area("Script and evidence JSON", json.dumps(script, ensure_ascii=False, indent=2),
                           height=400, max_chars=1_000_000, disabled=not editable)
        if st.form_submit_button("Save script version", disabled=not editable):
            try:
                new_id = script_studio.save_revision(project_id, revision_id, json.loads(raw))
            except (ValueError, RecursionError) as exc:
                st.error(str(exc))
            else:
                st.session_state[f"studio_saved_{plan_id}"] = new_id
                st.session_state["studio_notice"] = "Script version saved."
                st.rerun()

with storyboard_tab:
    index = st.selectbox(unit_name, range(len(units)), format_func=lambda value: f"{unit_name} {value + 1}",
                         key=f"unit_{revision_id}")
    unit = units[index]
    if documentary and isinstance(unit.get("visuals"), list):
        st.write("Cutaways and narration anchors")
        st.json(unit["visuals"], expanded=False)
    with st.form(f"storyboard_{revision_id}_{index}"):
        label = st.text_input(f"{unit_name} label", str(unit.get(label_key) or ""), max_chars=160,
                              disabled=not editable)
        narration = st.text_area("Narration", unit[narration_key], disabled=not editable)
        if not documentary:
            caption = st.text_area("On-screen caption", str(unit.get("caption") or ""), disabled=not editable)
            image = st.text_area("Visual direction", str(unit.get("image") or ""), disabled=not editable)
        position = st.number_input("Position", min_value=1, max_value=len(units), value=index + 1,
                                   disabled=not editable)
        if st.form_submit_button("Save storyboard version", disabled=not editable):
            updated = {**unit, label_key: label, narration_key: narration}
            if not documentary:
                updated.update(caption=caption, image=image)
            ordered = list(units)
            ordered.pop(index)
            ordered.insert(int(position) - 1, updated)
            try:
                new_id = script_studio.save_revision(project_id, revision_id, {**script, units_key: ordered})
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state[f"studio_saved_{plan_id}"] = new_id
                st.session_state["studio_notice"] = "Storyboard version saved."
                st.rerun()

with evidence_tab:
    dossier = script_studio.evidence_dossier(project_id, revision_id)
    st.caption("Open the original source and check its evidence before recording a decision.")
    st.download_button(
        "Download evidence dossier", json.dumps(dossier, ensure_ascii=False, indent=2),
        mime="application/json", file_name=f"evidence-{plan_id}-v{revision['version']}.json",
    )
    for issue in dossier["issues"]:
        st.caption(issue["message"])
    for kind, states in (("sources", research_verification.SOURCE_STATES), ("claims", research_verification.CLAIM_STATES)):
        rows = dossier[kind]
        if not rows:
            continue
        st.subheader(kind.title())
        id_key = f"{kind[:-1]}_id"
        items = {row[id_key]: row for row in rows}
        item_id = st.selectbox(f"Select {kind[:-1]}", list(items), key=f"item_{revision_id}_{kind}")
        item = items[item_id]
        current = item["review"] or {}
        if kind == "sources":
            st.text(f'{item["title"]}\n{item["publisher"]} · {item["published_at"]}')
            if item["url_valid"]:
                st.link_button("Open source", item["url"])
        else:
            st.text(item["text"])
            st.text(f'Evidence: {item["evidence"]}\nSources: {", ".join(item["source_ids"])}')
        choices = ["pending", *sorted(states - {"pending"})]
        with st.form(f"review_{revision_id}_{kind}_{item_id}"):
            status = st.selectbox("Decision", choices, index=choices.index(current.get("status", "pending")))
            notes = st.text_area("Review notes", current.get("notes", ""), max_chars=2000)
            if st.form_submit_button(f"Save {kind[:-1]} review"):
                try:
                    script_studio.save_review(project_id, revision_id, kind, item_id, status, notes)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["studio_notice"] = "Evidence review saved."
                    st.rerun()
