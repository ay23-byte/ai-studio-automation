"""YouTube uploader: private by default with channel verification.

Safety model (see docs/ARCHITECTURE.md, "Publishing safety"):

* Every new upload is PRIVATE and unscheduled. A global environment flag or a
  boolean argument cannot authorize publication. A scheduled public release
  requires a separate human decision tied to the exact file and remote metadata.
* Before the first write the authenticated channel is compared with
  ``YT_CHANNEL_ID`` / ``YT_CHANNEL_HANDLE``; a refresh token for a different
  channel can no longer upload to the wrong place.
* A description marker can help find an earlier upload, but absence from a
  search is not proof of absence. Independent runners do not share local intent
  or locks; YouTube offers no guaranteed idempotency key for this operation.
"""
import datetime, os, time
from pathlib import Path
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from core import config as _cfg
from core.config import (YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN, PRIVACY, PUBLISH_AT_IST)

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
_VERIFIED_CHANNEL = {}


class ChannelMismatchError(RuntimeError):
    """The OAuth credentials belong to a channel other than the configured one."""


class PublicPublishNotAuthorized(RuntimeError):
    """A non-private visibility change was requested without explicit authorization."""


class UploadVerificationError(RuntimeError):
    """The request may have uploaded a video, but private read-back failed."""

    def __init__(self, video_id: str, detail: str):
        self.video_id = str(video_id)
        super().__init__(f"Upload {self.video_id} is unverified: {detail}")


def public_publish_allowed() -> bool:
    """Legacy switch: global public authorization is deliberately unsupported."""
    return False


def resolve_privacy(requested=None, authorized=False) -> str:
    """New videos and playlists always start private; approval is separate."""
    del authorized
    value = str(requested or PRIVACY or "private").strip().lower()
    if value != "private":
        print(f"Visibility '{value}' requested; new uploads remain PRIVATE. "
              "Public scheduling requires a separate exact-video approval.")
    return "private"


def _normalise_handle(value) -> str:
    return str(value or "").strip().lower().lstrip("@").rstrip("/").split("/")[-1].lstrip("@")


def verify_channel(yt=None, force=False) -> dict:
    """Confirm the credentials belong to the configured channel; returns its identity.

    Set ``YT_CHANNEL_ID`` (most reliable) and/or ``YT_CHANNEL_HANDLE``. Set
    ``YT_CHANNEL_VERIFY=0`` only for deliberate uploads to another channel.
    """
    if os.getenv("YT_CHANNEL_VERIFY", "1").strip().lower() in {"0", "false", "no"}:
        return {"verified": False, "skipped": True}
    expected_id = str(getattr(_cfg, "YT_CHANNEL_ID", "") or "").strip()
    expected_handle = _normalise_handle(getattr(_cfg, "YT_CHANNEL_HANDLE", ""))
    if not expected_id and not expected_handle:
        return {"verified": False, "skipped": True}
    if _VERIFIED_CHANNEL and not force:
        return dict(_VERIFIED_CHANNEL)
    yt = yt or build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    response = yt.channels().list(part="id,snippet", mine=True).execute(num_retries=3)
    items = response.get("items") or []
    if not items:
        raise ChannelMismatchError(
            "The YouTube credentials are not attached to any channel; refusing to upload.")
    channel = items[0]
    snippet = channel.get("snippet") or {}
    actual_id = str(channel.get("id") or "")
    actual_handle = _normalise_handle(snippet.get("customUrl"))
    if expected_id and actual_id != expected_id:
        raise ChannelMismatchError(
            f"Authenticated channel {actual_id} ({snippet.get('title')}) is not the configured "
            f"YT_CHANNEL_ID {expected_id}; refusing to upload to the wrong channel.")
    if not expected_id and expected_handle and actual_handle != expected_handle:
        raise ChannelMismatchError(
            f"Authenticated channel handle @{actual_handle or 'unknown'} ({snippet.get('title')}) "
            f"is not the configured YT_CHANNEL_HANDLE @{expected_handle}; refusing to upload. "
            "Re-create YT_REFRESH_TOKEN while signed in to the correct channel, or set YT_CHANNEL_ID.")
    _VERIFIED_CHANNEL.update({"verified": True, "id": actual_id, "title": snippet.get("title"),
                              "handle": "@" + actual_handle if actual_handle else ""})
    print(f"YouTube channel verified: {snippet.get('title')} ({_VERIFIED_CHANNEL['handle'] or actual_id}).")
    return dict(_VERIFIED_CHANNEL)


def _creds():
    missing = [
        name for name, value in (
            ("YT_CLIENT_ID", YT_CLIENT_ID),
            ("YT_CLIENT_SECRET", YT_CLIENT_SECRET),
            ("YT_REFRESH_TOKEN", YT_REFRESH_TOKEN),
        ) if not value or not value.strip()
    ]
    if missing:
        raise RuntimeError(
            "YouTube upload is not configured. Missing credentials: "
            + ", ".join(missing)
            + ". Add them under GitHub Settings > Secrets and variables > Actions "
              "or to your local .env file. Never commit credentials."
        )
    c = Credentials(None, refresh_token=YT_REFRESH_TOKEN,
                    token_uri="https://oauth2.googleapis.com/token",
                    client_id=YT_CLIENT_ID, client_secret=YT_CLIENT_SECRET)
    c.refresh(Request())
    return c

def _publish_time():
    if not PUBLISH_AT_IST:
        return None
    try:
        hh, mm = (int(x) for x in PUBLISH_AT_IST.split(":"))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError
    except ValueError:
        raise ValueError("PUBLISH_AT_IST must use 24-hour HH:MM format, e.g. 19:00")
    now = datetime.datetime.now(IST)
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target <= now + datetime.timedelta(minutes=15):
        target += datetime.timedelta(days=1)
    return target.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

def description_with_marker(description: str, marker: str) -> str:
    """Append a complete marker without truncating the reviewed description."""
    if not isinstance(description, str) or not isinstance(marker, str) or not marker.strip() or "\n" in marker or "\r" in marker:
        raise ValueError("A single-line upload marker and description are required.")
    if marker in description.splitlines():
        return description
    return description + "\n\n" + marker if description else marker


def release_metadata_problems(stored: dict, expected: dict) -> list[str]:
    """Compare the publish metadata returned by YouTube with the reviewed request."""
    metadata = stored.get("metadata") if isinstance(stored.get("metadata"), dict) else {}
    problems = []
    for key in ("title", "description", "tags", "categoryId"):
        actual = metadata.get(key)
        if key == "tags" and actual is None:
            actual = []
        if actual != expected.get(key):
            problems.append(f"YouTube {key} differs from the reviewed upload metadata.")
    disclosure = expected.get("contains_synthetic")
    if disclosure is not None and stored.get("contains_synthetic") is not disclosure:
        problems.append("YouTube synthetic-media disclosure differs from the reviewed value.")
    return problems


def upload(video_path: Path, title: str, description: str, tags: list,
           category_id: str = "27", contains_synthetic: bool | None = None,
           privacy_status: str | None = None,
           disable_scheduling: bool = False, *,
           marker: str | None = None, authorized: bool = False,
           expected_sha256: str | None = None, expected_existing_id: str | None = None) -> str:
    """Serialize reviewed uploads by content hash on this shared build storage.

    This additional intent protects different local release entry points from
    inserting the same reviewed bytes concurrently or after an ambiguous crash.
    It cannot coordinate different build directories or ephemeral runners. The
    low-level call without a reviewed hash is retained for legacy integrations
    and is not a human-review or deduplication boundary.
    """
    kwargs = {"category_id": category_id, "contains_synthetic": contains_synthetic,
              "privacy_status": privacy_status, "disable_scheduling": disable_scheduling,
              "marker": marker, "authorized": authorized, "expected_sha256": expected_sha256,
              "expected_existing_id": expected_existing_id}
    if not expected_sha256:
        return _upload_private(video_path, title, description, tags, **kwargs)
    import re
    from filelock import FileLock, Timeout
    from core.review_contract import sha256_file
    from core.upload_guard import UploadIntent

    digest = str(expected_sha256).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or sha256_file(video_path) != digest:
        raise ValueError("The upload file changed after its human review.")
    identity_marker = f"AI-STUDIO-REVIEWED-SHA256:{digest}"
    description = description_with_marker(description, identity_marker)
    # Every reviewed upload carries the common content marker even when its
    # caller uses a second job-specific marker.
    kwargs["marker"] = marker or identity_marker
    directory = Path(_cfg.BUILD_DIR) / ".content-upload" / digest
    directory.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(directory / "upload.lock"), timeout=0):
            intent = UploadIntent(directory, identity_marker, digest)
            existing = intent.begin(find_private_video_by_marker)
            video_id = None
            try:
                existing = existing or find_private_video_by_marker(identity_marker)
                if existing and expected_existing_id and str(existing) != str(expected_existing_id):
                    raise UploadVerificationError(str(expected_existing_id),
                                                  "The content marker points to a different video.")
                kwargs["expected_existing_id"] = existing or expected_existing_id
                video_id = _upload_private(video_path, title, description, tags, **kwargs)
                intent.verified(video_id)
                return video_id
            except Exception as exc:
                known = getattr(exc, "video_id", None) or video_id or existing or expected_existing_id
                try:
                    intent.unverified(known)
                except OSError:
                    # The pending record is still safer than an unrecorded retry.
                    pass
                if video_id and not getattr(exc, "video_id", None):
                    raise UploadVerificationError(video_id, "Local upload-intent persistence failed.") from exc
                raise
    except Timeout as exc:
        raise RuntimeError("Another upload of these reviewed bytes is already in progress.") from exc


def _upload_private(video_path: Path, title: str, description: str, tags: list,
                    category_id: str = "27", contains_synthetic: bool | None = None,
                    privacy_status: str | None = None,
                    disable_scheduling: bool = False, *,
                    marker: str | None = None, authorized: bool = False,
                    expected_sha256: str | None = None, expected_existing_id: str | None = None) -> str:
    """Upload a video as PRIVATE with no scheduled public release.

    ``disable_scheduling`` and ``authorized`` are retained for compatibility,
    but neither can bypass private-by-default uploads.
    ``marker`` is appended to the description. A matching, verified private
    upload is reused when the lookup finds it; a missing result is not proof
    that no upload exists. Callers must also preserve their local intent.
    """
    if not isinstance(title, str) or not title.strip() or len(title) > 100:
        raise ValueError("The approved title must contain 1–100 characters.")
    if not isinstance(description, str) or not isinstance(tags, list) or len(tags) > 30:
        raise ValueError("The approved description or tags are invalid.")
    if any(not isinstance(tag, str) or not tag.strip() for tag in tags):
        raise ValueError("Every approved tag must be a non-empty string.")
    if contains_synthetic is not None and type(contains_synthetic) is not bool:
        raise ValueError("Synthetic-media disclosure must be true, false, or unspecified.")
    if marker:
        description = description_with_marker(description, marker)
    if len(description.encode("utf-8")) > 5000:
        raise ValueError("The approved description and identity markers exceed the YouTube limit.")
    video_path = Path(video_path)
    if expected_sha256:
        from core.review_contract import sha256_file
        if sha256_file(video_path) != str(expected_sha256).lower():
            raise ValueError("The upload file changed after its human review.")
    expected = {"title": title, "description": description, "tags": list(tags),
                "categoryId": str(category_id), "contains_synthetic": contains_synthetic}
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    channel = verify_channel(yt, force=True)
    if not channel.get("verified") or not channel.get("id"):
        raise ChannelMismatchError("Configure and verify the target YouTube channel before uploading.")
    if expected_existing_id and not marker:
        raise ValueError("Reconciling an upload requires its original idempotency marker.")
    if marker:
        existing = find_private_video_by_marker(marker)
        if expected_existing_id and str(existing or "") != str(expected_existing_id):
            raise UploadVerificationError(expected_existing_id,
                                          "The previously found marker is no longer confirmed; no new upload was attempted.")
        if existing:
            print(f"An upload carrying marker {marker} already exists ({existing}); not uploading again.")
            _confirm_private_upload(yt, existing, expected_channel_id=channel["id"], expected_metadata=expected)
            return existing
    # Legacy flags cannot schedule or change visibility of a new upload.
    del disable_scheduling
    status = {"selfDeclaredMadeForKids": False, "privacyStatus": resolve_privacy(privacy_status, authorized)}
    if contains_synthetic is not None:
        status["containsSyntheticMedia"] = contains_synthetic
    body = {"snippet": {"title": title, "description": description,
                        "tags": list(tags), "categoryId": str(category_id)},
            "status": status}
    req = yt.videos().insert(part="snippet,status", body=body,
                              media_body=MediaFileUpload(str(video_path),
                                                         mimetype="video/mp4", resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk(num_retries=5)
    video_id = str(resp.get("id") or "")
    if not video_id:
        raise RuntimeError("YouTube did not return an upload ID.")
    _confirm_private_upload(yt, video_id, expected_channel_id=channel["id"], expected_metadata=expected)
    if expected_sha256 and sha256_file(video_path) != str(expected_sha256).lower():
        raise UploadVerificationError(video_id, "The local video changed while the upload was in progress.")
    return video_id


def get_video_release_snapshot(vid: str, *, youtube=None) -> dict:
    """Read privacy, channel and publish-relevant metadata from YouTube."""
    yt = youtube or build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    items = yt.videos().list(part="status,snippet", id=vid).execute(num_retries=3).get("items") or []
    if not items:
        return {"found": False}
    status = items[0].get("status") or {}
    snippet = items[0].get("snippet") or {}
    metadata = {key: snippet.get(key) for key in (
        "title", "description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage", "thumbnails")}
    return {"found": True, "privacy_status": status.get("privacyStatus"),
            "publish_at": status.get("publishAt"), "upload_status": status.get("uploadStatus"),
            "channel_id": snippet.get("channelId"), "metadata": metadata,
            "contains_synthetic": status.get("containsSyntheticMedia")}


def _confirm_private_upload(youtube, video_id: str, *, expected_channel_id: str,
                            expected_metadata: dict, attempts: int = 3) -> dict:
    """Require remote acceptance and an unscheduled PRIVATE read-back.

    A successful insert response alone is not an upload receipt. A few bounded
    retries handle a newly created video not being visible to ``videos.list`` yet.
    The exception carries the ID so callers can recover without a duplicate.
    """
    detail = "YouTube did not return the video."
    for attempt in range(max(1, attempts)):
        try:
            stored = get_video_release_snapshot(video_id, youtube=youtube)
        except Exception as exc:
            stored = {"found": False}
            detail = f"Could not read back privacy ({type(exc).__name__})."
        if stored.get("found"):
            privacy = stored.get("privacy_status")
            state = stored.get("upload_status")
            if privacy != "private" or stored.get("publish_at"):
                raise UploadVerificationError(video_id, "YouTube did not store an unscheduled PRIVATE video.")
            if not expected_channel_id or stored.get("channel_id") != expected_channel_id:
                raise UploadVerificationError(video_id, "The upload is not on the verified YouTube channel.")
            problems = release_metadata_problems(stored, expected_metadata)
            if problems:
                raise UploadVerificationError(video_id, " ".join(problems))
            if state in {"uploaded", "processed"}:
                return stored
            if state in {"failed", "rejected", "deleted"}:
                raise UploadVerificationError(video_id, f"YouTube upload status is {state!r}.")
            detail = f"YouTube upload status is {state!r}, not accepted."
        if attempt + 1 < attempts:
            time.sleep(min(4, 2 ** attempt))
    raise UploadVerificationError(video_id, detail)


def get_video_status(vid: str, *, include_description: bool = False) -> dict:
    """Read back the privacy/processing state YouTube actually stored."""
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    items = yt.videos().list(part="status,snippet", id=vid).execute(num_retries=3).get("items") or []
    if not items:
        return {"found": False}
    status = items[0].get("status") or {}
    snippet = items[0].get("snippet") or {}
    result = {"found": True, "privacy_status": status.get("privacyStatus"),
              "publish_at": status.get("publishAt"), "upload_status": status.get("uploadStatus"),
              "channel_id": snippet.get("channelId"), "title": snippet.get("title")}
    if include_description:
        result["description"] = snippet.get("description")
    return result


def schedule_video(vid: str, publish_at: datetime.datetime, *, authorized: bool = False,
                   job_id: int | None = None):
    """Serialize a human-approved public schedule against local metadata changes."""
    del authorized  # A boolean and the legacy environment switch are not approval.
    if type(job_id) is not int or job_id < 1:
        raise PublicPublishNotAuthorized("Public scheduling needs an exact-video approval for a local job.")
    from filelock import Timeout
    from core.upload_guard import job_lock
    try:
        with job_lock(_cfg.BUILD_DIR, job_id):
            return _schedule_video_locked(vid, publish_at, job_id=job_id)
    except Timeout as exc:
        raise PublicPublishNotAuthorized("Another release operation is already in progress for this job.") from exc


def _schedule_video_locked(vid: str, publish_at: datetime.datetime, *, job_id: int):
    if not isinstance(publish_at, datetime.datetime) or publish_at.tzinfo is None:
        raise ValueError("Publishing date/time must include a timezone.")
    publish_utc = publish_at.astimezone(datetime.timezone.utc)
    if publish_utc <= datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=15):
        raise ValueError("Choose a publishing time at least 15 minutes in the future.")
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    from core.public_release import PublicApprovalRequired, assert_schedule_approved
    try:
        approval = assert_schedule_approved(job_id, vid, publish_utc, youtube=yt)
    except PublicApprovalRequired as exc:
        raise PublicPublishNotAuthorized(str(exc)) from exc
    yt.videos().update(
        part="status",
        body={"id": vid, "status": {
            "privacyStatus": "private",
            "publishAt": publish_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        }}
    ).execute()
    stored = get_video_release_snapshot(vid, youtube=yt)
    try:
        read_back = datetime.datetime.fromisoformat(str(stored.get("publish_at") or "").replace("Z", "+00:00"))
    except ValueError:
        read_back = None
    approved_snapshot = approval["snapshot"]
    if (not stored.get("found") or stored.get("privacy_status") != "private" or not read_back
            or stored.get("channel_id") != approved_snapshot["channel_id"]
            or stored.get("metadata") != approved_snapshot["metadata"]
            or stored.get("contains_synthetic") != approved_snapshot.get("contains_synthetic")
            or read_back.tzinfo is None
            or read_back.astimezone(datetime.timezone.utc).replace(microsecond=0)
            != publish_utc.replace(microsecond=0)):
        raise RuntimeError("YouTube did not confirm the requested public schedule; check the channel before retrying.")


def set_video_privacy(vid: str, privacy: str, *, authorized: bool = False):
    del authorized
    if privacy not in {"private", "unlisted", "public"}:
        raise ValueError("Privacy must be private, unlisted, or public.")
    if privacy != "private":
        raise PublicPublishNotAuthorized(
            "Direct non-private visibility changes are unavailable; use the exact-video public approval workflow.")
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    yt.videos().update(
        part="status",
        body={"id": vid, "status": {"privacyStatus": privacy}}
    ).execute()

def add_to_playlist(vid: str, playlist_title: str):
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    pid = None
    r = yt.playlists().list(part="snippet,status", mine=True, maxResults=50).execute()
    for it in r.get("items", []):
        if (it.get("snippet") or {}).get("title") == playlist_title:
            if (it.get("status") or {}).get("privacyStatus") != "private":
                raise RuntimeError("The existing playlist is not private; refusing to expose this video's title.")
            pid = it["id"]
            break
    if not pid:
        pid = yt.playlists().insert(part="snippet,status",
            body={"snippet": {"title": playlist_title},
                  # New playlists start private; a private video in a public
                  # playlist would still advertise its title.
                  "status": {"privacyStatus": resolve_privacy(os.getenv("PLAYLIST_PRIVACY", "private"))}}
        ).execute()["id"]
    yt.playlistItems().insert(part="snippet",
        body={"snippet": {"playlistId": pid,
                          "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()

def post_comment(vid: str, text: str):
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    yt.commentThreads().insert(part="snippet",
        body={"snippet": {"videoId": vid,
                          "topLevelComment": {"snippet": {"textOriginal": text}}}}).execute()


def _marker_match(yt, video_ids, marker: str) -> str | None:
    """Return the id of the video whose description carries ``marker``.

    Raises when such a video exists but is not private: that needs a human, not
    a second upload.
    """
    ids = [str(item) for item in video_ids if item]
    for start in range(0, len(ids), 50):
        batch = ids[start:start + 50]
        details = yt.videos().list(part="snippet,status", id=",".join(batch)).execute(num_retries=5)
        for video in details.get("items", []):
            description = str((video.get("snippet") or {}).get("description") or "")
            if marker not in description.splitlines():
                continue
            video_id = str(video.get("id") or (batch[0] if len(batch) == 1 else ""))
            if not video_id:
                raise RuntimeError("YouTube returned a matching video without an id; refusing to upload again.")
            status = video.get("status") or {}
            privacy = str(status.get("privacyStatus") or "")
            if privacy != "private" or status.get("publishAt"):
                raise RuntimeError(
                    f"Existing video {video_id} has the source-run marker but is not private or has "
                    "a public schedule; refusing another upload. Review its privacy manually.")
            return video_id
    return None


def _recent_upload_ids(yt, limit: int = 100) -> list[str]:
    """Ids of the channel's most recent uploads, read from its uploads playlist.

    This does not depend on search indexing and uses fewer quota units, but
    the playlist can also lag or omit an upload. A miss never proves absence.
    """
    channels = yt.channels().list(part="contentDetails", mine=True).execute(num_retries=5)
    items = channels.get("items") or []
    if not isinstance(items, list) or not items:
        return []
    playlist = (((items[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads"))
    if not isinstance(playlist, str) or not playlist:
        return []
    found, token = [], None
    while len(found) < limit:
        page = yt.playlistItems().list(part="contentDetails", playlistId=playlist, maxResults=50,
                                       pageToken=token).execute(num_retries=5)
        for item in page.get("items") or []:
            video_id = (item.get("contentDetails") or {}).get("videoId")
            if video_id:
                found.append(str(video_id))
        token = page.get("nextPageToken")
        if not isinstance(token, str) or not token:
            break
    return found[:limit]


def find_private_video_by_marker(marker: str) -> str | None:
    """Try to find a private upload carrying this exact description marker.

    The channel's recent uploads are checked first, then YouTube search. API
    failures propagate. Either source can be incomplete or delayed, and remote
    descriptions can change; a missing result does not make a retry safe.
    """
    marker = str(marker or "").strip()
    if not marker:
        raise ValueError("An upload idempotency marker is required.")
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    recent = _marker_match(yt, _recent_upload_ids(yt), marker)
    if recent:
        return recent
    response = yt.search().list(
        part="id", forMine=True, type="video", q=marker, maxResults=50
    ).execute(num_retries=5)
    return _marker_match(yt, [(item.get("id") or {}).get("videoId") for item in response.get("items", [])],
                         marker)


def wait_processed(vid: str, max_wait: int = 600) -> str:
    yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
    start = time.time()
    while time.time() - start < max_wait:
        r = yt.videos().list(part="status", id=vid).execute()
        items = r.get("items", [])
        if not items:
            return "not_found"
        us = items[0].get("status", {}).get("uploadStatus", "")
        if us == "processed":
            return "ok"
        if us in ("failed", "rejected", "deleted"):
            return us
        time.sleep(20)
    return "timeout"

def set_video_thumbnail(vid: str, image_path: Path, *, job_id: int | None = None):
    """Change a local job's private, unscheduled thumbnail and invalidate public approval.

    YouTube does not return a reliable thumbnail checksum. The operator must
    inspect the resulting image and approve a new public snapshot afterward.
    """
    if type(job_id) is not int or job_id < 1:
        raise PublicPublishNotAuthorized("Thumbnail changes require the associated local job ID.")
    image_path = Path(image_path)
    if not image_path.is_file():
        raise FileNotFoundError(f"Thumbnail file not found: {image_path}")
    from filelock import Timeout
    from core.upload_guard import job_lock
    try:
        with job_lock(_cfg.BUILD_DIR, job_id):
            from core.db import get_video
            from core.public_release import APPROVAL_FILE
            row = get_video(job_id)
            if not row or str(row.get("youtube_id") or "") != str(vid) or row.get("scheduled_at"):
                raise PublicPublishNotAuthorized("This thumbnail is not linked to an unscheduled local job.")
            yt = build("youtube", "v3", credentials=_creds(), cache_discovery=False)
            channel = verify_channel(yt, force=True)
            remote = get_video_release_snapshot(vid, youtube=yt)
            if (not channel.get("verified") or not channel.get("id") or not remote.get("found")
                    or remote.get("channel_id") != channel["id"] or remote.get("privacy_status") != "private"
                    or remote.get("publish_at") or remote.get("upload_status") not in {"uploaded", "processed"}):
                raise PublicPublishNotAuthorized("Thumbnail changes require an unscheduled PRIVATE video on the verified channel.")
            # Invalidate before the write, even if the API response is ambiguous.
            (Path(_cfg.BUILD_DIR) / f"job_{job_id}" / APPROVAL_FILE).unlink(missing_ok=True)
            yt.thumbnails().set(
                videoId=vid,
                media_body=MediaFileUpload(str(image_path), mimetype="image/jpeg")
            ).execute()
    except Timeout as exc:
        raise PublicPublishNotAuthorized("Another release operation is already in progress for this job.") from exc
