"""Generate and inspect project images, footage and narration auditions."""

import mimetypes

import streamlit as st

from core import asset_studio, projects, script_studio

st.set_page_config(page_title="Asset Studio · AI Studio", layout="wide")
st.title("Asset Studio")

if message := st.session_state.pop("studio_asset_notice", ""):
    st.success(message)
if message := st.session_state.pop("studio_asset_error", ""):
    st.error(message)

labels = {row["id"]: f'{row["title"]} · #{row["id"]}' for row in projects.list_projects()}
if not labels:
    st.info("Create a brief in Projects before generating an asset.")
    st.stop()

project_id = st.selectbox("Project", list(labels), format_func=labels.get)
ready = asset_studio.availability()
provider = st.selectbox(
    "Provider", list(asset_studio.PROVIDERS),
    format_func=lambda name: f'{asset_studio.PROVIDERS[name][0]}{" · Missing prerequisites" if not ready[name] else ""}',
)
kind = asset_studio.PROVIDERS[provider][1]
st.caption("Remote availability is checked when you request an asset. Every result requires review before use.")
plans = script_studio.list_completed_plans(project_id)
plan_labels = {row["id"]: f'{row["topic"]} · #{row["id"]}' for row in plans}
plan_id = None
if plans:
    plan_id = st.selectbox("Draft context", [None, *plan_labels],
                           format_func=lambda key: plan_labels.get(key, "Project brief only"))
revision_id, unit_index, suggested = None, None, ""
if plan_id is not None:
    versions = script_studio.list_revisions(project_id, plan_id)
    if versions:
        version_labels = {row["id"]: f'Version {row["version"]}' for row in versions}
        revision_id = st.selectbox("Script version", list(version_labels), format_func=version_labels.get,
                                   key=f"asset_revision_{plan_id}")
        revision = script_studio.get_revision(project_id, revision_id)
        documentary = revision["format"] == "longform"
        key, label = ("sections", "Chapter") if documentary else ("scenes", "Scene")
        units = revision["script"][key]
        unit_index = st.selectbox("Storyboard entry", range(len(units)),
                                  format_func=lambda index: f"{label} {index + 1}", key=f"asset_unit_{revision_id}")
        unit = units[unit_index]
        if kind == "audio":
            suggested = unit["narration" if documentary else "say"]
        elif documentary:
            beats = unit.get("visuals") or []
            if isinstance(beats, list):
                suggested = next((str(beat.get("visual_prompt") or "") for beat in beats
                                  if isinstance(beat, dict) and beat.get("visual_prompt")), "")
        else:
            suggested = str(unit.get("image") or "")
    else:
        st.info("Import this draft in Script Studio to use its storyboard text as a starting point.")

if kind == "audio":
    st.caption("Auditions use the project language and the selected engine. Chatterbox uses its default speaker.")
    st.caption("Edit the audition text below. Configured pronunciation overrides also apply.")
elif provider == "footage":
    st.caption("Describe the footage to search for. The existing relevance and licensing checks apply.")
elif provider == "openvino":
    st.caption("Local video generation requires an exported OpenVINO model and can take several minutes.")

limit = 480 if kind == "audio" else 800
with st.form(f"request_asset_{project_id}_{provider}_{revision_id}_{unit_index}"):
    prompt = st.text_area("Audition text" if kind == "audio" else "Visual description",
                          value=suggested[:limit], max_chars=limit)
    gender, speed, pronunciation = "male", 1.0, ""
    if kind == "audio":
        if provider == "edge":
            gender = st.selectbox("Voice", ["male", "female"], format_func=str.title)
        speed = st.slider("Playback speed", 0.85, 1.10, 1.0, 0.01)
        pronunciation = st.text_area("Pronunciation overrides", max_chars=1700,
                                     placeholder="GPS = जी पी एस\nNIT Hamirpur = एन आई टी हमीरपुर",
                                     help="Enter one term and spoken form per line. These changes apply only to this audition.")
    if st.form_submit_button("Request asset", type="primary", disabled=not ready[provider]):
        try:
            with st.spinner("Waiting for the selected provider…"):
                asset_id = asset_studio.create_asset(project_id, provider, prompt, revision_id=revision_id,
                                                      unit_index=unit_index, gender=gender, speed=speed,
                                                      pronunciation=pronunciation)
        except (ValueError, RuntimeError) as exc:
            st.session_state["studio_asset_error"] = str(exc)
        else:
            st.session_state[f"new_asset_{project_id}"] = asset_id
            st.session_state["studio_asset_notice"] = "Asset saved."
        st.rerun()

st.subheader("Project assets")
records = asset_studio.list_assets(project_id)
if not records:
    st.info("Generated assets and failed requests will appear here.")
    st.stop()
asset_labels = {row["id"]: f'{asset_studio.ASSET_TYPES[row["provider"]][0]} · {row["status"].title()} · {row["created_at"]} · {row["id"][:6]}'
                for row in records}
active_key = f"studio_asset_{project_id}"
if new_asset := st.session_state.pop(f"new_asset_{project_id}", None):
    st.session_state[active_key] = new_asset
selected = st.selectbox("Asset history", list(asset_labels), format_func=asset_labels.get, key=active_key)
asset = asset_studio.get_asset(project_id, selected)
st.text(asset["prompt"])
if asset["status"] != "completed":
    st.info(f'Request status · {asset["status"].title()}')
    st.stop()

try:
    path = asset_studio.asset_path(project_id, selected)
except ValueError as exc:
    st.error(str(exc))
    st.stop()

media = asset["media"]
st.text(f'Actual provider: {media.get("provider") or media.get("source") or "Unknown"}')
if media.get("synthetic_visual"):
    st.caption("AI-generated visual")
if media.get("voice"):
    st.text(f'Voice: {media["voice"]}')
if media.get("pronunciation"):
    with st.expander("Pronunciation overrides for this audition"):
        st.text("\n".join(f"{term} → {spoken}" for term, spoken in media["pronunciation"].items()))
render = {"image": st.image, "audio": st.audio, "video": st.video}[asset_studio.ASSET_TYPES[asset["provider"]][1]]
render(str(path))
if media.get("waveform"):
    st.caption("Peak audio level")
    st.line_chart(media["waveform"])
st.download_button("Download asset", path.read_bytes(), file_name=path.name,
                   mime=mimetypes.guess_type(path.name)[0] or "application/octet-stream")
for key, name in (("page_url", "Source page"), ("source_url", "Original source"), ("licence_url", "License terms")):
    if media.get(key):
        st.link_button(name, media[key])
st.text(media.get("attribution_text") or media.get("licence") or media.get("license")
        or media.get("licence_status") or media.get("model_license_review") or "Review provider terms and rights before use.")
if asset["revision_id"] is not None:
    st.caption(f'Linked script revision #{asset["revision_id"]}, storyboard entry {asset["unit_index"] + 1}'
               if asset["unit_index"] is not None else f'Linked script revision #{asset["revision_id"]}')
