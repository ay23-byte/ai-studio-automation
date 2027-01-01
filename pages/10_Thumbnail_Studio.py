"""Compose and export versioned thumbnails from project imagery."""

from PIL import Image, ImageDraw
import streamlit as st

from core import asset_studio, projects, thumbnail

st.set_page_config(page_title="Thumbnail Studio · AI Studio", layout="wide")
st.title("Thumbnail Studio")

labels = {item["id"]: f'{item["title"]} · #{item["id"]}' for item in projects.list_projects()}
if not labels:
    st.info("Create a project before composing a thumbnail.")
    st.stop()

project_id = st.selectbox("Project", list(labels), format_func=labels.get)
history = {
    item["id"]: item["prompt"]
    for item in asset_studio.list_assets(project_id, provider="thumbnail")
}
history_key = f"thumbnail_history_{project_id}"
if saved_id := st.session_state.pop(f"new_thumbnail_{project_id}", None):
    st.session_state[history_key] = saved_id
    st.success("Thumbnail version saved.")

selected = st.selectbox(
    "Edit from", [None, *history], key=history_key,
    format_func=lambda value: f'{history[value]} · {value[:6]}' if value else "New design",
)
version = asset_studio.get_asset(project_id, selected) if selected else None
settings = version["media"] if version else {}
images = {
    item["id"]: item["prompt"]
    for item in asset_studio.list_assets(project_id)
    if item["status"] == "completed" and asset_studio.PROVIDERS.get(item["provider"], (None, None))[1] == "image"
}

edit, preview = st.columns([1, 1])
with edit:
    if not images:
        st.info("Generate or source a project image in Asset Studio to use as the background.")
    else:
        with st.form(f"thumbnail_{project_id}_{selected}"):
            ids = list(images)
            default_image = settings.get("background_id")
            background_id = st.selectbox("Background", ids, index=ids.index(default_image) if default_image in ids else 0,
                                         format_func=lambda value: f"{images[value][:64]} · {value[:6]}")
            title = st.text_input("Title text", value=version["prompt"] if version else "", max_chars=120)
            styles, positions = list(thumbnail.STUDIO_STYLES), list(thumbnail.TITLE_POSITIONS)
            style = st.selectbox("Style", styles, index=styles.index(settings.get("style", "bold")), format_func=str.title)
            position = st.selectbox("Title position", positions, index=positions.index(settings.get("position", "bottom")),
                                    format_func=str.title)
            weight = st.selectbox("Font weight", ["Bold", "Regular"], index=0 if settings.get("bold", True) else 1)
            submitted = st.form_submit_button("Render and save", type="primary")
        if submitted:
            try:
                saved_id = asset_studio.save_thumbnail(project_id, background_id, title, style=style,
                                                       position=position, bold=weight == "Bold", parent_id=selected)
            except ValueError as exc:
                st.error(str(exc))
            except OSError:
                st.error("The background or thumbnail file could not be opened or saved.")
            else:
                st.session_state[f"new_thumbnail_{project_id}"] = saved_id
                st.rerun()

with preview:
    if version:
        try:
            path = asset_studio.asset_path(project_id, selected)
            with Image.open(path) as saved:
                image = saved.copy()
            jpeg = path.read_bytes()
        except (OSError, ValueError):
            st.error("The saved thumbnail is unavailable.")
            st.stop()
        if st.checkbox("Show title safe area"):
            ImageDraw.Draw(image).rectangle(thumbnail.SAFE_AREA, outline="#64f8e8", width=4)
        st.image(image.resize((320, 180), Image.Resampling.LANCZOS), caption="Preview at 320 × 180")
        st.download_button("Download 1280 × 720 JPEG", jpeg, file_name=f"thumbnail-{selected[:8]}.jpg", mime="image/jpeg")
        if source_url := settings.get("page_url") or settings.get("source_url"):
            st.link_button("Background source", source_url)
        if terms_url := settings.get("licence_url"):
            st.link_button("Background license", terms_url)
        st.text(settings.get("attribution_text") or settings.get("licence") or settings.get("license")
                or "Review the background rights before publishing.")
    else:
        st.info("Saved designs appear here with a preview and JPEG download.")
