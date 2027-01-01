"""Arrange project assets and export a local edit preview."""

import json

import pandas as pd
import streamlit as st

from core import asset_studio, preview_queue, projects, timeline, timeline_preview

st.set_page_config(page_title="Timeline · AI Studio", layout="wide")
st.title("Timeline")

if notice := st.session_state.pop("timeline_notice", ""):
    st.success(notice)

project_labels = {row["id"]: f'{row["title"]} · #{row["id"]}' for row in projects.list_projects()}
if not project_labels:
    st.info("Create a project to start a timeline.")
    st.stop()

project_id = st.selectbox("Project", list(project_labels), format_func=project_labels.get)
versions = timeline.list_versions(project_id)
selected = None
master = None
if versions:
    labels = {row["id"]: f'Version {row["version"]}' for row in versions}
    version_key = f"timeline_version_{project_id}"
    if created := st.session_state.pop(f"timeline_saved_{project_id}", None):
        st.session_state[version_key] = created
    selected = st.selectbox("Timeline version", list(labels), format_func=labels.get, key=version_key)
    master = timeline.get_version(project_id, selected)["timeline"]
    st.caption(f'{master["total_frames"] / master["fps"]:.2f} seconds · {master["fps"]} fps')
editable = not versions or selected == versions[0]["id"]

asset_ids = {row["id"] for row in asset_studio.list_assets(project_id) if row["status"] == "completed"}
if master:
    asset_ids.update(clip["asset_id"] for clip in master["visuals"])
    if master["audio"]:
        asset_ids.add(master["audio"]["asset_id"])
visual, narration = {}, {}
for asset_id in sorted(asset_ids):
    asset = asset_studio.get_asset(project_id, asset_id)
    label = f'{asset_studio.ASSET_TYPES[asset["provider"]][0]} · {asset["prompt"][:42]} · {asset_id[:8]}'
    track = narration if asset_studio.ASSET_TYPES[asset["provider"]][1] == "audio" else visual
    track[label] = asset

if not visual:
    st.info("Save an image or video in Asset Studio before starting a timeline.")
    st.stop()

visual_labels = {asset["id"]: label for label, asset in visual.items()}
audio_labels = {asset["id"]: label for label, asset in narration.items()}
fps = timeline.FPS
if master:
    clips = [{"Position": index, "Asset": visual_labels[clip["asset_id"]], "In point (s)": clip["start_frame"] / fps,
              "Length (s)": clip["frames"] / fps} for index, clip in enumerate(master["visuals"], 1)]
    cues = [{"Start (s)": cue["start_frame"] / fps, "End (s)": cue["end_frame"] / fps, "Caption": cue["text"]}
            for cue in master["captions"]]
    voice = master["audio"]
else:
    label, asset = next(iter(visual.items()))
    length = min(3.0, asset["media"].get("duration_seconds", 3.0))
    frame_length = int(length * fps) / fps
    clips, cues, voice = [{"Position": 1, "Asset": label, "In point (s)": 0.0, "Length (s)": frame_length}], [], None

if not editable:
    st.info("Open the latest version to make edits. Earlier versions can still be previewed.")

with st.form(f"timeline_edit_{project_id}_{selected}"):
    st.subheader("Visual track")
    st.caption("Add or remove rows, use position to change the order, and set an in point and length to trim video.")
    clip_rows = st.data_editor(
        pd.DataFrame(clips), num_rows="dynamic", hide_index=True, disabled=not editable,
        column_config={
            "Asset": st.column_config.SelectboxColumn(options=list(visual), required=True),
            "Position": st.column_config.NumberColumn(min_value=1, max_value=12, step=1, required=True),
            "In point (s)": st.column_config.NumberColumn(min_value=0.0, max_value=120.0, step=0.01, default=0.0),
            "Length (s)": st.column_config.NumberColumn(min_value=0.1, max_value=120.0, step=0.01, required=True),
        },
    )
    st.subheader("Narration track")
    options = [None, *narration]
    audio_asset = st.selectbox(
        "Narration asset", options, index=options.index(audio_labels[voice["asset_id"]]) if voice else 0,
        format_func=lambda label: label or "No narration", disabled=not editable,
    )
    offset_column, level_column = st.columns(2)
    offset = offset_column.number_input("Narration offset (s)", 0.0, 120.0,
                                        voice["offset_frames"] / fps if voice else 0.0, 0.01, disabled=not editable)
    volume = level_column.slider("Narration volume", 0.0, 2.0, voice["volume"] if voice else 1.0, 0.05,
                                disabled=not editable)
    st.subheader("Caption track")
    cue_rows = st.data_editor(
        pd.DataFrame(cues, columns=["Start (s)", "End (s)", "Caption"]).astype(
            {"Start (s)": "float64", "End (s)": "float64", "Caption": "string"},
        ), num_rows="dynamic", hide_index=True, disabled=not editable,
        column_config={
            "Start (s)": st.column_config.NumberColumn(min_value=0.0, max_value=120.0, step=0.01, required=True),
            "End (s)": st.column_config.NumberColumn(min_value=0.0, max_value=120.0, step=0.01, required=True),
            "Caption": st.column_config.TextColumn(required=True, max_chars=180),
        },
    )
    if st.form_submit_button("Save timeline version", type="primary", disabled=not editable):
        if clip_rows.isna().any().any() or cue_rows.isna().any().any():
            st.error("Fill each track row completely or remove the incomplete row.")
        elif clip_rows["Position"].duplicated().any():
            st.error("Give each visual clip a distinct position.")
        else:
            new_clips = [{"asset_id": visual[row["Asset"]]["id"], "start": row["In point (s)"], "duration": row["Length (s)"]}
                         for row in clip_rows.sort_values("Position").to_dict("records")]
            audio = {"asset_id": narration[audio_asset]["id"], "offset": offset, "volume": volume} if audio_asset else None
            captions = [{"start": row["Start (s)"], "end": row["End (s)"], "text": row["Caption"]}
                        for row in cue_rows.to_dict("records")]
            try:
                new_version = timeline.save(project_id, selected, new_clips, audio, captions)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state[f"timeline_saved_{project_id}"] = new_version
                st.session_state["timeline_notice"] = "Timeline version saved."
                st.rerun()

if selected is not None:
    st.subheader("Export preview")
    st.caption("Exports use the saved timeline version. Review the media and rights before using a draft externally.")
    job = preview_queue.latest(project_id, selected)
    active = job is not None and job["status"] in {"queued", "running"}
    actions = st.columns(3)
    if actions[0].button("Queue preview", key=f"queue_preview_{selected}", disabled=active):
        preview_queue.enqueue(project_id, selected)
        st.rerun()
    actions[1].button("Refresh status", key=f"refresh_preview_{selected}")
    if active and actions[2].button("Cancel preview", key=f"cancel_preview_{selected}",
                                   disabled=bool(job["cancel_requested"])):
        preview_queue.cancel(project_id, job["id"])
        st.rerun()
    if job:
        st.write(f'Job #{job["id"]} · {job["status"].title()} · Attempts {job["attempts"]}')
        if active and job["cancel_requested"]:
            st.info("Cancellation requested. The worker will stop at the next render checkpoint.")
        else:
            st.text(job["message"])
        with st.expander("Preview activity"):
            st.dataframe(job["events"], hide_index=True)
    if not job or job["status"] == "queued":
        st.caption("Use python -m scripts.preview_worker to process queued previews.")
    preview = timeline_preview.get_preview(project_id, selected)
    if preview:
        st.video(str(preview))
        st.download_button("Download MP4", preview.read_bytes(), file_name=preview.name, mime="video/mp4")
    st.download_button("Download edit decisions", json.dumps(master, ensure_ascii=False, indent=2),
                       file_name=f"timeline-{selected}.json", mime="application/json")
