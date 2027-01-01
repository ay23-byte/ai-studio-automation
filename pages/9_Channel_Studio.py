"""Project release checks and verified-channel analytics."""

from datetime import date, timedelta

import streamlit as st

from core import analytics, asset_studio, channel_studio, config, projects
from core.publish import DuplicateUpload
from core.release_gate import ReleaseBlocked

st.set_page_config(page_title="Channel Studio · AI Studio", layout="wide")
st.title("Channel Studio")
release_tab, analytics_tab = st.tabs(["Project publishing", "Channel analytics"])

if message := st.session_state.pop("channel_studio_notice", ""):
    st.success(message)

with release_tab:
    st.caption("Review and upload a completed production job as a private, unscheduled YouTube video.")
    labels = {row["id"]: f'{row["title"]} · #{row["id"]}' for row in projects.list_projects()}
    if not labels:
        st.info("Create a project and attach its completed production job.")
    else:
        project_id = st.selectbox("Project", list(labels), format_func=labels.get)
        jobs = {row["id"]: row for row in projects.list_project_jobs(project_id)}
        if not jobs:
            st.info("Attach a production job on the Projects page to check its release status.")
        else:
            job_id = st.selectbox("Production job", list(jobs), key=f"channel_job_{project_id}",
                                  format_func=lambda value: f'{jobs[value]["title"] or "Untitled"} · #{value}')
            job = jobs[job_id]
            st.text(f'Stored job status: {job["status"] or "Unknown"}')
            if profile := channel_studio.job_channel_profile(project_id, job_id):
                st.text(f'Brand profile: {profile["name"]}')
            target = config.YT_CHANNEL_ID or config.YT_CHANNEL_HANDLE
            st.text(f"Configured YouTube target: {target or 'Missing'}")
            st.caption("The target is verified against the connected Google account. Brand profiles organize jobs.")

            if receipt := channel_studio.release_receipt(project_id, job_id):
                with st.expander("Last upload receipt", expanded=not bool(job["youtube_id"])):
                    st.json(receipt)
            if job["youtube_id"]:
                st.text(f'YouTube video ID: {job["youtube_id"]}')
                if st.button("Read live YouTube status", key=f"channel_status_{job_id}"):
                    try:
                        status = channel_studio.check_uploaded_video(project_id, job_id)
                    except Exception:
                        st.error("Could not read the video on the configured YouTube channel.")
                    else:
                        st.json(status)
                thumbnails = {
                    item["id"]: item["prompt"] or item["id"][:8]
                    for item in asset_studio.list_assets(project_id, provider="thumbnail")
                    if item["status"] == "completed"
                }
                if thumbnails:
                    selected = st.selectbox("Project thumbnail", list(thumbnails),
                                            format_func=thumbnails.get, key=f"thumbnail_{job_id}",
                                            index=None, placeholder="Choose a saved thumbnail")
                    if st.button("Apply to private video", key=f"apply_thumbnail_{job_id}",
                                 disabled=selected is None):
                        try:
                            channel_studio.apply_project_thumbnail(project_id, job_id, selected)
                        except Exception:
                            st.error("Could not apply the thumbnail. Check the saved export and that the video is private and unscheduled.")
                        else:
                            st.success("YouTube accepted the thumbnail change.")
            else:
                check_key = f"channel_preflight_{project_id}_{job_id}"
                if st.button("Check private release", key=f"channel_check_{job_id}"):
                    st.session_state.pop(check_key, None)
                    try:
                        result = channel_studio.prepare_release(project_id, job_id)
                        if result["status"] == "dry_run":
                            st.session_state[check_key] = {
                                **result["metadata"],
                                "reviewed_sha": result["gate"]["human_review"]["video_sha256"],
                            }
                    except ReleaseBlocked as exc:
                        for reason in exc.reasons:
                            st.warning(reason)
                    except DuplicateUpload as exc:
                        st.warning(str(exc))
                    except Exception:
                        st.error("Could not prepare the release. Check the stored build and review package.")
                if preview := st.session_state.get(check_key):
                    st.text(preview["title"])
                    with st.expander("YouTube description and tags"):
                        st.text(preview["description"])
                        st.write(preview["tags"])
                    with st.form(f"channel_upload_{job_id}"):
                        confirmed = st.checkbox("Upload this reviewed job privately to the configured channel")
                        submit = st.form_submit_button("Upload private video")
                        if submit and not confirmed:
                            st.warning("Confirm the private upload before continuing.")
                        elif submit:
                            try:
                                with st.spinner("Uploading and checking stored privacy on YouTube…"):
                                    result = channel_studio.upload_private(project_id, job_id, preview["reviewed_sha"])
                            except ReleaseBlocked as exc:
                                for reason in exc.reasons:
                                    st.warning(reason)
                            except ValueError as exc:
                                st.warning(str(exc))
                            except Exception:
                                st.error("The private release could not be confirmed. Check the upload receipt or provider settings.")
                            else:
                                st.session_state.pop(check_key, None)
                                if result["status"] == "uploaded" and result.get("privacy_verified"):
                                    st.session_state["channel_studio_notice"] = "YouTube confirmed a private, unscheduled upload."
                                st.rerun()

with analytics_tab:
    st.caption("Compare the configured channel across two equal periods using YouTube Analytics.")
    with st.form("channel_comparison"):
        start = st.date_input("Reporting start", value=date.today() - timedelta(days=31))
        end = st.date_input("Reporting end", value=date.today() - timedelta(days=2))
        if st.form_submit_button("Compare periods"):
            st.session_state.pop("channel_studio_comparison", None)
            try:
                st.session_state["channel_studio_comparison"] = analytics.compare_channel_periods(start, end)
            except ValueError as exc:
                st.error(str(exc))
            except Exception:
                st.error("Could not read analytics. Verify the configured channel, OAuth scopes and API availability.")
    if report := st.session_state.get("channel_studio_comparison"):
        current, previous = report["current"], report["previous"]
        st.subheader(report["channel_title"])
        st.text(f'{current["start"]} to {current["end"]} compared with {previous["start"]} to {previous["end"]}')
        metrics = {
            "views": "Views", "estimatedMinutesWatched": "Watch time (min)",
            "averageViewDuration": "Average view duration (s)", "subscribersGained": "Subscribers gained",
            "likes": "Likes", "comments": "Comments",
        }
        records = []
        for name, label in metrics.items():
            now, then = current["metrics"].get(name), previous["metrics"].get(name)
            records.append({"Metric": label, "Current": "Unavailable" if now is None else str(now),
                            "Previous": "Unavailable" if then is None else str(then),
                            "Change": "Unavailable" if now is None or then is None else f"{now - then:+g}"})
        st.dataframe(records, hide_index=True)
