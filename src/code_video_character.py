"""Character storytelling renderer (mission §6.7).

A structured, deterministic storytelling backend: characters and
environments are declared once as validated appearance specifications and
drawn by pure functions, so the same character id renders the same way in
every scene (identity and appearance consistency by construction, never by
re-generation).  Scenes reference only declared characters/environments,
camera direction, dialogue and story acts are validated before a single
frame is drawn, and every asset declares its origin ("original" or an
https attribution URL) so licensing is fail-closed.

No external assets are loaded and no model-generated code is executed:
frames are composed with Pillow from the validated spec and streamed into
FFmpeg exactly like the native V3 renderer.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
import textwrap
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin, probe_streams

MAX_STORY_BYTES = 512000
MAX_SCENES = 120
MAX_CHARACTERS = 24
MAX_ENVIRONMENTS = 16
FPS = 24
AGE_BANDS = ("children", "family", "teen", "general")
LANGUAGES = ("english", "hindi", "hinglish")
SHAPES = ("round", "tall", "wide")
EYES = ("dot", "line")
ACCESSORIES = ("none", "cap", "bow", "glasses")
STYLES = ("day", "night", "indoor", "space", "forest")
BEATS = ("setup", "development", "climax", "resolution")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_ORIGIN_URL = re.compile(r"^https://[^\s]+$")
# Lexical screen for age_band=children.  This is a bounded word screen, not
# a claim of full content moderation; unresolved concerns escalate to review.
_CHILD_BLOCKED = ("blood", "kill", "killed", "gun", "dead", "death", "damn",
                  "hell", "sexy", "drug", "drugs", "weapon", "bomb")
_DEVANAGARI = re.compile("[\u0900-\u097F]")

_FONT_CANDIDATES = (
    ("devanagari", ("NotoSansDevanagari-Regular.ttf", "NotoSansDevanagari.ttf",
                    "Mangal.ttf")),
    ("latin", ("DejaVuSans.ttf", "NotoSans-Regular.ttf", "Arial Unicode MS")),
)


def _fail(message):
    raise ValueError(message)


def _check_str(value, path, lo, hi):
    if not isinstance(value, str) or not lo <= len(value.strip()) <= hi:
        _fail(f"{path} must be a string of length {lo}..{hi}")
    return value.strip()


def _check_id(value, path):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value):
        _fail(f"{path} must match [A-Za-z0-9_-] with max 40 characters")
    return value


def _check_color(value, path):
    if not isinstance(value, str) or not _HEX.fullmatch(value):
        _fail(f"{path} must be a #rrggbb colour")
    return value.lower()


def _check_origin(value, path):
    if value == "original":
        return value
    if isinstance(value, str) and _ORIGIN_URL.fullmatch(value):
        return value
    _fail(f"{path} must be 'original' or an https attribution URL")


def _check_number(value, path, lo, hi):
    if type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi:
        _fail(f"{path} must be a number in {lo}..{hi}")
    return float(value)


def _screen_for_age(text, age_band, path):
    if age_band != "children":
        return
    lowered = text.lower()
    for word in _CHILD_BLOCKED:
        if re.search(r"\b" + re.escape(word) + r"\b", lowered):
            _fail(f"{path} contains {word!r}, which fails the children "
                  "age-band lexical screen; revise the story or age band")


def validate_story(story):
    """Validate a complete character-story specification, fail-closed."""
    if not isinstance(story, dict):
        _fail("story must be an object")
    required = {"title", "language", "age_band", "characters", "environments", "scenes"}
    if not required <= set(story):
        _fail(f"story missing fields: {sorted(required - set(story))}")
    extra = set(story) - required - {"acts"}
    if extra:
        _fail(f"story has unknown fields: {sorted(extra)}")
    title = _check_str(story["title"], "title", 1, 120)
    if story["language"] not in LANGUAGES:
        _fail(f"language must be one of {LANGUAGES}")
    age_band = story["age_band"]
    if age_band not in AGE_BANDS:
        _fail(f"age_band must be one of {AGE_BANDS}")
    _screen_for_age(title, age_band, "title")

    characters = story["characters"]
    if not isinstance(characters, list) or not 1 <= len(characters) <= MAX_CHARACTERS:
        _fail(f"characters must contain 1..{MAX_CHARACTERS} entries")
    char_ids = set()
    for index, char in enumerate(characters):
        path = f"characters[{index}]"
        if not isinstance(char, dict) or set(char) != {"id", "name", "appearance", "origin"}:
            _fail(f"{path} must declare exactly id, name, appearance, origin")
        cid = _check_id(char["id"], f"{path}.id")
        if cid in char_ids:
            _fail(f"duplicate character id {cid!r}")
        char_ids.add(cid)
        char["name"] = _check_str(char["name"], f"{path}.name", 1, 60)
        _screen_for_age(char["name"], age_band, f"{path}.name")
        _check_origin(char["origin"], f"{path}.origin")
        look = char["appearance"]
        if not isinstance(look, dict) or set(look) != {"shape", "body", "accent", "eyes", "accessory"}:
            _fail(f"{path}.appearance must declare shape, body, accent, eyes, accessory")
        if look["shape"] not in SHAPES:
            _fail(f"{path}.appearance.shape must be one of {SHAPES}")
        if look["eyes"] not in EYES:
            _fail(f"{path}.appearance.eyes must be one of {EYES}")
        if look["accessory"] not in ACCESSORIES:
            _fail(f"{path}.appearance.accessory must be one of {ACCESSORIES}")
        _check_color(look["body"], f"{path}.appearance.body")
        _check_color(look["accent"], f"{path}.appearance.accent")

    environments = story["environments"]
    if not isinstance(environments, list) or not 1 <= len(environments) <= MAX_ENVIRONMENTS:
        _fail(f"environments must contain 1..{MAX_ENVIRONMENTS} entries")
    env_ids = set()
    for index, env in enumerate(environments):
        path = f"environments[{index}]"
        if not isinstance(env, dict) or set(env) != {"id", "style", "palette", "origin"}:
            _fail(f"{path} must declare exactly id, style, palette, origin")
        eid = _check_id(env["id"], f"{path}.id")
        if eid in env_ids:
            _fail(f"duplicate environment id {eid!r}")
        env_ids.add(eid)
        if env["style"] not in STYLES:
            _fail(f"{path}.style must be one of {STYLES}")
        palette = env["palette"]
        if not isinstance(palette, dict) or set(palette) != {"sky", "ground"}:
            _fail(f"{path}.palette must declare sky and ground")
        _check_color(palette["sky"], f"{path}.palette.sky")
        _check_color(palette["ground"], f"{path}.palette.ground")
        _check_origin(env["origin"], f"{path}.origin")

    scenes = story["scenes"]
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
        _fail(f"scenes must contain 1..{MAX_SCENES} entries")
    scene_ids = set()
    total = 0.0
    for index, scene in enumerate(scenes):
        path = f"scenes[{index}]"
        allowed = {"id", "environment_id", "character_ids", "action",
                   "duration", "camera", "beat", "dialogue"}
        if not isinstance(scene, dict) or not {"id", "environment_id",
                                                "character_ids", "action",
                                                "duration"} <= set(scene):
            _fail(f"{path} must declare id, environment_id, character_ids, action, duration")
        if set(scene) - allowed:
            _fail(f"{path} has unknown fields: {sorted(set(scene) - allowed)}")
        sid = _check_id(scene["id"], f"{path}.id")
        if sid in scene_ids:
            _fail(f"duplicate scene id {sid!r}")
        scene_ids.add(sid)
        if scene["environment_id"] not in env_ids:
            _fail(f"{path}.environment_id {scene['environment_id']!r} is not declared")
        cids = scene["character_ids"]
        if not isinstance(cids, list) or not 1 <= len(cids) <= 4:
            _fail(f"{path}.character_ids must list 1..4 characters")
        for cid in cids:
            if cid not in char_ids:
                _fail(f"{path} references undeclared character {cid!r}")
        if len(set(cids)) != len(cids):
            _fail(f"{path}.character_ids must not repeat a character")
        scene["action"] = _check_str(scene["action"], f"{path}.action", 1, 200)
        _screen_for_age(scene["action"], age_band, f"{path}.action")
        scene["duration"] = _check_number(scene["duration"], f"{path}.duration", 1, 60)
        total += scene["duration"]
        if "beat" in scene and scene["beat"] not in BEATS:
            _fail(f"{path}.beat must be one of {BEATS}")
        camera = scene.get("camera")
        if camera is not None:
            if not isinstance(camera, dict) or set(camera) - {"zoom", "pan_x", "pan_y"}:
                _fail(f"{path}.camera may only declare zoom, pan_x, pan_y")
            if "zoom" in camera:
                camera["zoom"] = _check_number(camera["zoom"], f"{path}.camera.zoom", 1, 2.5)
            if "pan_x" in camera:
                camera["pan_x"] = _check_number(camera["pan_x"], f"{path}.camera.pan_x", -1, 1)
            if "pan_y" in camera:
                camera["pan_y"] = _check_number(camera["pan_y"], f"{path}.camera.pan_y", -1, 1)
        dialogue = scene.get("dialogue")
        if dialogue is not None:
            if not isinstance(dialogue, dict) or set(dialogue) != {"speaker_id", "text"}:
                _fail(f"{path}.dialogue must declare speaker_id and text")
            if dialogue["speaker_id"] not in cids:
                _fail(f"{path}.dialogue speaker must appear in this scene")
            dialogue["text"] = _check_str(dialogue["text"], f"{path}.dialogue.text", 1, 240)
            _screen_for_age(dialogue["text"], age_band, f"{path}.dialogue.text")
    if total < 1:
        _fail("scene durations must total at least 1 second")

    if "acts" in story:
        acts = story["acts"]
        if not isinstance(acts, list) or not acts:
            _fail("acts must be a non-empty list when present")
        covered = []
        for index, act in enumerate(acts):
            path = f"acts[{index}]"
            if not isinstance(act, dict) or set(act) != {"name", "scene_ids"}:
                _fail(f"{path} must declare name and scene_ids")
            _check_str(act["name"], f"{path}.name", 1, 60)
            ids = act["scene_ids"]
            if not isinstance(ids, list) or not ids:
                _fail(f"{path}.scene_ids must be a non-empty list")
            covered.extend(ids)
        if covered != [scene["id"] for scene in scenes]:
            _fail("acts must partition scenes in order without gaps or repeats")
    return story


def _hex(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def _pick_font(text):
    candidates = _FONT_CANDIDATES[0][1] if _DEVANAGARI.search(text) \
        else _FONT_CANDIDATES[1][1]
    from PIL import ImageFont
    for name in candidates:
        try:
            return ImageFont.truetype(name, 24)
        except OSError:
            continue
    # Fall back to the repository-bundled fonts (assets/fonts) via the shared
    # script-aware resolver. Bare-name lookup alone fails on hosts without
    # system fonts even though the bundle ships covering faces.
    from core.fonts import font_path
    bundled = font_path(text, bold=False)
    if bundled:
        try:
            return ImageFont.truetype(bundled, 24)
        except OSError:
            pass
    script = "Devanagari" if _DEVANAGARI.search(text) else "Latin"
    _fail(f"No installed font covers {script} text; install a covering font "
          f"(tried {list(candidates)} plus bundled assets/fonts)")


def _draw_character(draw, char, box, frame_w):
    """Draw one character purely from its validated appearance spec."""
    look = char["appearance"]
    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    body = _hex(look["body"])
    accent = _hex(look["accent"])
    shape = look["shape"]
    if shape == "round":
        head_r = height * 0.32
        cx, cy = (x0 + x1) / 2, y0 + height * 0.42
        draw.ellipse([cx - head_r, cy - head_r, cx + head_r, cy + head_r],
                     fill=body, outline=accent, width=max(2, frame_w // 400))
        torso_top = cy + head_r * 0.8
        draw.rounded_rectangle([x0 + width * 0.22, torso_top,
                                x1 - width * 0.22, y1],
                               radius=height * 0.12, fill=body)
        eye_y = cy - head_r * 0.15
    elif shape == "tall":
        draw.rounded_rectangle([x0 + width * 0.3, y0 + height * 0.08,
                                x1 - width * 0.3, y1],
                               radius=width * 0.18, fill=body,
                               outline=accent, width=max(2, frame_w // 400))
        eye_y = y0 + height * 0.22
    else:  # wide
        draw.ellipse([x0, y0 + height * 0.2, x1, y1], fill=body,
                     outline=accent, width=max(2, frame_w // 400))
        eye_y = y0 + height * 0.45
    eye_dx = width * 0.16
    cx = (x0 + x1) / 2
    eye_r = max(3, int(height * 0.035))
    if look["eyes"] == "dot":
        draw.ellipse([cx - eye_dx - eye_r, eye_y - eye_r,
                      cx - eye_dx + eye_r, eye_y + eye_r], fill=(20, 24, 32))
        draw.ellipse([cx + eye_dx - eye_r, eye_y - eye_r,
                      cx + eye_dx + eye_r, eye_y + eye_r], fill=(20, 24, 32))
    else:
        for sign in (-1, 1):
            draw.line([(cx + sign * eye_dx - eye_r, eye_y),
                       (cx + sign * eye_dx + eye_r, eye_y)],
                      fill=(20, 24, 32), width=max(2, eye_r // 2))
    accessory = look["accessory"]
    if accessory == "cap":
        draw.rounded_rectangle([cx - eye_dx - eye_r * 2, eye_y - height * 0.16,
                                cx + eye_dx + eye_r * 2, eye_y - height * 0.07],
                               radius=eye_r, fill=accent)
    elif accessory == "bow":
        draw.polygon([(cx - eye_r * 3, eye_y - height * 0.12),
                      (cx, eye_y - height * 0.09),
                      (cx - eye_r * 3, eye_y - height * 0.06)], fill=accent)
        draw.polygon([(cx + eye_r * 3, eye_y - height * 0.12),
                      (cx, eye_y - height * 0.09),
                      (cx + eye_r * 3, eye_y - height * 0.06)], fill=accent)
    elif accessory == "glasses":
        draw.ellipse([cx - eye_dx - eye_r * 2, eye_y - eye_r * 2,
                      cx - eye_dx + eye_r * 2, eye_y + eye_r * 2],
                     outline=accent, width=max(2, eye_r // 2))
        draw.ellipse([cx + eye_dx - eye_r * 2, eye_y - eye_r * 2,
                      cx + eye_dx + eye_r * 2, eye_y + eye_r * 2],
                     outline=accent, width=max(2, eye_r // 2))


def _draw_environment(draw, env, size):
    width, height = size
    sky = _hex(env["palette"]["sky"])
    ground = _hex(env["palette"]["ground"])
    horizon = int(height * 0.62)
    for step in range(horizon):
        ratio = step / max(1, horizon)
        draw.line([(0, step), (width, step)],
                  fill=tuple(int(sky[i] * (1 - ratio) + ground[i] * ratio * 0.4)
                             for i in range(3)))
    draw.rectangle([0, horizon, width, height], fill=ground)
    style = env["style"]
    if style == "night":
        for i in range(28):
            x = (i * 97) % width
            y = (i * 53) % max(1, horizon - 20)
            draw.ellipse([x, y, x + 3, y + 3], fill=(235, 240, 255))
        draw.ellipse([width * 0.78, height * 0.08, width * 0.88, height * 0.16],
                     fill=(240, 240, 210))
    elif style == "day":
        draw.ellipse([width * 0.76, height * 0.07, width * 0.88, height * 0.17],
                     fill=(253, 224, 71))
    elif style == "indoor":
        draw.rectangle([width * 0.08, height * 0.18, width * 0.3, height * 0.5],
                       fill=(250, 244, 224), outline=(120, 100, 70), width=4)
        draw.rectangle([width * 0.68, height * 0.3, width * 0.92, height * 0.62],
                       fill=(220, 210, 190), outline=(120, 100, 70), width=4)
    elif style == "space":
        for i in range(40):
            x = (i * 71) % width
            y = (i * 131) % height
            draw.ellipse([x, y, x + 2, y + 2], fill=(255, 255, 255))
        draw.ellipse([width * 0.1, height * 0.1, width * 0.26, height * 0.24],
                     fill=(120, 160, 255))
    elif style == "forest":
        for i in range(7):
            x = width * (0.06 + 0.14 * i)
            draw.polygon([(x, horizon), (x + width * 0.05, horizon - height * 0.22),
                          (x + width * 0.1, horizon)], fill=(34, 90, 50))


def _compose_frame(story, scene_index, local_t, size, fonts):
    """Compose one RGB frame for a scene at local progress 0..1."""
    from PIL import Image, ImageDraw
    width, height = size
    image = Image.new("RGB", (width, height), (16, 24, 39))
    draw = ImageDraw.Draw(image)
    scene = story["scenes"][scene_index]
    env = next(e for e in story["environments"] if e["id"] == scene["environment_id"])
    _draw_environment(draw, env, size)
    cast = [c for c in story["characters"] if c["id"] in scene["character_ids"]]
    slots = len(cast)
    slot_w = width / max(slots, 1)
    base_bottom = height * 0.78
    for slot, char in enumerate(cast):
        pad = slot_w * 0.16
        box = (slot * slot_w + pad, base_bottom - height * 0.34,
               (slot + 1) * slot_w - pad, base_bottom)
        _draw_character(draw, char, box, width)
    # Action line (small, top-left) keeps scene intent visible to reviewers.
    action_font = fonts["small"]
    for line_no, line in enumerate(textwrap.wrap(scene["action"], width=48)[:2]):
        draw.text((int(width * 0.05), int(height * 0.04) + line_no * 26),
                  line, font=action_font, fill=(225, 232, 244))
    dialogue = scene.get("dialogue")
    if dialogue:
        speaker = next(c for c in cast if c["id"] == dialogue["speaker_id"])
        text = f"{speaker['name']}: {dialogue['text']}"
        box_h = int(height * 0.16)
        draw.rectangle([0, height - box_h, width, height], fill=(10, 14, 22))
        wrapped = textwrap.wrap(text, width=52)[:3]
        for line_no, line in enumerate(wrapped):
            draw.text((int(width * 0.05),
                       height - box_h + 14 + line_no * 30),
                      line, font=fonts["dialogue"], fill=(240, 244, 252))
    camera = scene.get("camera") or {}
    zoom = camera.get("zoom", 1.0)
    pan_x = camera.get("pan_x", 0.0)
    pan_y = camera.get("pan_y", 0.0)
    # Gentle deterministic drift so camera direction reads as movement.
    zoom = zoom + 0.04 * local_t
    crop_w, crop_h = width / zoom, height / zoom
    cx = width / 2 + pan_x * (width - crop_w) / 2
    cy = height / 2 + pan_y * (height - crop_h) / 2
    left = min(max(0, cx - crop_w / 2), width - crop_w)
    top = min(max(0, cy - crop_h / 2), height - crop_h)
    cropped = image.crop((int(left), int(top),
                          int(left + crop_w), int(top + crop_h)))
    return cropped.resize((width, height))


def _title_card(story, size, fonts, progress):
    from PIL import Image, ImageDraw
    width, height = size
    image = Image.new("RGB", (width, height), (12, 18, 30))
    draw = ImageDraw.Draw(image)
    fade = max(0.0, min(1.0, progress))
    overlay = tuple(int(240 * fade) for _ in range(3))
    title_lines = textwrap.wrap(story["title"], width=30)[:3]
    for i, line in enumerate(title_lines):
        draw.text((int(width * 0.1), int(height * 0.36) + i * 54), line,
                  font=fonts["title"], fill=overlay)
    names = ", ".join(c["name"] for c in story["characters"])[:90]
    draw.text((int(width * 0.1), int(height * 0.62)), names,
              font=fonts["small"], fill=(180, 190, 210))
    return image


def _allocate_frames(durations, total_frames):
    """Largest-remainder allocation of frames across scene durations."""
    weight = sum(durations)
    exact = [d / weight * total_frames for d in durations]
    counts = [max(1, int(math.floor(x))) for x in exact]
    while sum(counts) > total_frames:
        index = max(range(len(counts)), key=lambda i: counts[i])
        counts[index] -= 1
    remainder = total_frames - sum(counts)
    order = sorted(range(len(durations)),
                   key=lambda i: exact[i] - math.floor(exact[i]), reverse=True)
    for i in order[:remainder]:
        counts[i] += 1
    return counts


def _fonts_for(story):
    """Resolve one script-covering font family at consistent sizes."""
    sample = story["title"]
    for scene in story["scenes"]:
        sample += " " + scene["action"]
        if scene.get("dialogue"):
            sample += " " + scene["dialogue"]["text"]
    base = _pick_font(sample)
    candidates = _FONT_CANDIDATES[0][1] if _DEVANAGARI.search(sample) \
        else _FONT_CANDIDATES[1][1]
    from PIL import ImageFont

    def font(px):
        for cand in candidates:
            try:
                return ImageFont.truetype(cand, px)
            except OSError:
                continue
        from core.fonts import font_path
        bundled = font_path(sample, bold=False)
        if bundled:
            try:
                return ImageFont.truetype(bundled, px)
            except OSError:
                pass
        return base

    size = base.size
    return {"title": font(max(40, size * 2)),
            "dialogue": font(max(24, size)),
            "small": font(max(18, int(size * 0.8)))}


def render_story(story, audio, output, *, vertical=True, transcript=None):
    """Render a validated story against narration audio to MP4+h264+AAC."""
    if isinstance(story, (str, Path)):
        path = Path(story)
        if path.stat().st_size > MAX_STORY_BYTES:
            _fail("story specification exceeds size limit")
        story = json.loads(path.read_text(encoding="utf-8"))
    story = validate_story(story)
    audio = Path(audio)
    if not audio.is_file():
        _fail("narration audio is missing")
    info = probe_streams(audio)
    if not info.get("has_audio") or info.get("duration_seconds", 0) < 1:
        _fail("narration audio must contain an audio stream of at least 1 second")
    duration = info["duration_seconds"]
    size = (1080, 1920) if vertical else (1920, 1080)
    total_frames = max(len(story["scenes"]), round(duration * FPS))
    scene_frames = _allocate_frames([s["duration"] for s in story["scenes"]],
                                    total_frames)
    fonts = _fonts_for(story)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    title_frames = min(60, max(24, scene_frames[0] // 3))
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR") if k in os.environ}
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        target = Path(tmp) / "story.mp4"
        command = [ffmpeg_bin(), "-nostdin", "-v", "error", "-y",
                   "-f", "rawvideo", "-pix_fmt", "rgb24",
                   "-s", f"{size[0]}x{size[1]}", "-r", str(FPS), "-i", "-",
                   "-i", str(audio),
                   "-c:v", "libx264", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-b:a", "128k", "-shortest",
                   "-movflags", "+faststart", str(target)]
        with subprocess.Popen(command, stdin=subprocess.PIPE, env=env) as proc:
            try:
                frame_index = 0
                for scene_index, count in enumerate(scene_frames):
                    for local in range(count):
                        progress = local / max(1, count - 1)
                        if scene_index == 0 and frame_index < title_frames:
                            image = _title_card(
                                story, size, fonts,
                                min(1.0, frame_index / max(1, title_frames // 2)))
                        else:
                            image = _compose_frame(story, scene_index, progress,
                                                   size, fonts)
                        proc.stdin.write(image.tobytes())
                        frame_index += 1
                proc.stdin.close()
                timeout = min(1800, max(120, int(duration * 10)))
                if proc.wait(timeout=timeout):
                    raise RuntimeError("FFmpeg failed while encoding the story")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    try:
                        proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        pass
        rendered = probe_streams(target)
        if (not rendered.get("has_video") or not rendered.get("has_audio") or
                (rendered.get("width"), rendered.get("height")) != size or
                abs(rendered.get("duration_seconds", 0) - duration) > 0.35):
            raise RuntimeError("Character story clip failed media QA")
        os.replace(target, output)
    return output


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--story", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--landscape", action="store_true")
    args = parser.parse_args()
    print(render_story(args.story, args.audio, args.output,
                       vertical=not args.landscape))


if __name__ == "__main__":
    main()
