"""Versioned edit decisions for a project preview."""

import json
import math

from core import asset_studio, db, projects

FPS = 30
MAX_SECONDS = 120


class TimelineConflict(ValueError):
    """Another editor saved a version after this timeline was opened."""


def _number(value, label: str, lower: float, upper: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not lower <= value <= upper:
        raise ValueError(f"{label} must be between {lower:g} and {upper:g}.")
    return float(value)


def _frame(value, label: str, lower: float = 0, upper: float = MAX_SECONDS) -> int:
    return round(_number(value, label, lower, upper) * FPS)


def _media(project_id: int, asset_id: str, kinds: set[str]) -> dict:
    if not isinstance(asset_id, str) or not asset_id:
        raise ValueError("Select an asset from this project.")
    asset = asset_studio.get_asset(project_id, asset_id)
    kind = asset_studio.ASSET_TYPES[asset["provider"]][1]
    if asset["status"] != "completed" or kind not in kinds:
        raise ValueError("Select a completed asset of the requested media type.")
    return asset


def validate(project_id: int, visuals: list[dict], audio: dict | None, captions: list[dict]) -> dict:
    project = projects.get_project(project_id)
    if not isinstance(visuals, list) or not 1 <= len(visuals) <= 12:
        raise ValueError("Add 1–12 visual clips to the timeline.")
    clips = []
    for index, clip in enumerate(visuals, start=1):
        if not isinstance(clip, dict):
            raise ValueError(f"Visual clip {index} must be an object.")
        asset_id = clip.get("asset_id")
        asset = _media(project_id, asset_id, {"image", "video"})
        kind = asset_studio.ASSET_TYPES[asset["provider"]][1]
        start = _frame(clip.get("start", 0), "Clip in point")
        length = _frame(clip.get("duration"), "Clip duration", 0.1)
        if kind == "image" and start:
            raise ValueError("Still images start at zero.")
        if kind == "video" and (start + length) / FPS > asset["media"]["duration_seconds"] + 0.001:
            raise ValueError(f"Visual clip {index} ends after its source video.")
        clips.append({"asset_id": asset_id, "start_frame": start, "frames": length})
    total = sum(clip["frames"] for clip in clips)
    if total > MAX_SECONDS * FPS:
        raise ValueError(f"The combined timeline cannot exceed {MAX_SECONDS} seconds.")

    narration = None
    if audio is not None:
        if not isinstance(audio, dict):
            raise ValueError("Select a valid narration clip.")
        asset_id = audio.get("asset_id")
        _media(project_id, asset_id, {"audio"})
        offset = _frame(audio.get("offset", 0), "Narration offset")
        if offset >= total:
            raise ValueError("Narration must start before the visual track ends.")
        narration = {"asset_id": asset_id, "offset_frames": offset,
                     "volume": _number(audio.get("volume", 1), "Narration volume", 0, 2)}

    if not isinstance(captions, list) or len(captions) > 36:
        raise ValueError("Use at most 36 captions in one preview.")
    cues = []
    for cue in captions:
        if not isinstance(cue, dict) or not isinstance(cue.get("text"), str):
            raise ValueError("Enter caption text for every cue.")
        # One plain-text line per cue keeps SRT timing and markup controlled by the renderer.
        spoken = " ".join(cue["text"].replace("<", "‹").replace(">", "›")
                          .replace("{", "(").replace("}", ")").replace("\\", "∖").split())
        if not 1 <= len(spoken) <= 180:
            raise ValueError("Each caption needs 1–180 characters.")
        start = _frame(cue.get("start"), "Caption start")
        end = _frame(cue.get("end"), "Caption end")
        if not start < end <= total:
            raise ValueError("Captions must end after their start and within the timeline.")
        cues.append({"start_frame": start, "end_frame": end, "text": spoken})
    cues.sort(key=lambda cue: cue["start_frame"])
    if any(right["start_frame"] < left["end_frame"] for left, right in zip(cues, cues[1:])):
        raise ValueError("Caption times cannot overlap.")

    return {"schema": 1, "format": project["format"], "fps": FPS, "total_frames": total,
            "visuals": clips, "audio": narration, "captions": cues}


def list_versions(project_id: int) -> list[dict]:
    with db.transaction() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT id, version, created_at FROM timeline_versions WHERE project_id=? ORDER BY version DESC",
            (project_id,),
        )]


def save(project_id: int, base_id: int | None, visuals: list[dict], audio: dict | None, captions: list[dict]) -> int:
    decision_list = validate(project_id, visuals, audio, captions)
    with db.transaction() as conn:
        conn.execute("BEGIN IMMEDIATE")
        latest = conn.execute(
            "SELECT id, version FROM timeline_versions WHERE project_id=? ORDER BY version DESC LIMIT 1", (project_id,),
        ).fetchone()
        if (latest["id"] if latest else None) != base_id:
            raise TimelineConflict("A newer timeline exists. Open the latest version before saving.")
        version = latest["version"] + 1 if latest else 1
        return conn.execute(
            "INSERT INTO timeline_versions(project_id, version, timeline_json) VALUES (?, ?, ?)",
            (project_id, version, json.dumps(decision_list, ensure_ascii=False)),
        ).lastrowid


def get_version(project_id: int, version_id: int) -> dict:
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM timeline_versions WHERE project_id=? AND id=?", (project_id, version_id),
        ).fetchone()
    if row is None:
        raise projects.ProjectNotFound("Timeline version does not exist in this project.")
    version = dict(row)
    version["timeline"] = json.loads(version.pop("timeline_json"))
    return version
