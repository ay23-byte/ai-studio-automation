"""Create several readable 1280x720 YouTube thumbnail options."""
import os
import subprocess
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps
from core.ffmpeg_utils import ffmpeg_bin, render_timeout

SIZE = (1280, 720)
SAFE_AREA = (64, 40, 1216, 680)
STUDIO_STYLES = {
    "bold": ("#101d35", "#ffd052"),
    "cinematic": ("#150e22", "#efae8e"),
    "minimal": ("#092021", "#7de1cc"),
}
TITLE_POSITIONS = ("top", "center", "bottom")


def _font(size, bold=True, text=""):
    """Script-aware font: Devanagari titles need a Devanagari face, not Arial."""
    from core.fonts import load_font
    return load_font(size, bold, text)


def _source_frame(source: Path, work: Path):
    source = Path(source)
    if source.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}:
        frame = work / "thumbnail_source.jpg"
        subprocess.run(
            [ffmpeg_bin(), "-y", "-loglevel", "error", "-ss", "1",
             "-i", str(source), "-frames:v", "1", str(frame)],
            check=True,
         timeout=render_timeout())
        return frame
    return source


def _wrap(draw, text, font, max_width, max_lines=3):
    words, lines, current = str(text or "New Video").split(), [], ""
    for word in words:
        test = f"{current} {word}".strip()
        if current and draw.textbbox((0, 0), test, font=font)[2] > max_width:
            lines.append(current)
            current = word
        else:
            current = test
    if current:
        lines.append(current)
    return lines[:max_lines]


def compose_project_thumbnail(background, title, *, style, position, bold):
    """Return a 1280×720 composition, keeping the complete title inside the safe area."""
    panel, accent = STUDIO_STYLES[style]
    result = ImageOps.fit(ImageOps.exif_transpose(background).convert("RGB"), SIZE,
                          method=Image.Resampling.LANCZOS)
    layer = Image.new("RGBA", SIZE)
    draw = ImageDraw.Draw(layer)
    margin, inset, far, lower = SAFE_AREA
    width = SIZE[0] - 2 * margin - 72
    for size in range(92, 27, -4):
        font = _font(size, bold, title)
        lines = _wrap(draw, title, font, width, max_lines=None)
        if len(lines) <= 3 and max(draw.textlength(line, font=font) for line in lines) <= width:
            break
    else:
        raise ValueError("The title cannot fit. Shorten it or add spaces between long words.")

    line_height = round(size * 1.23)
    height = len(lines) * line_height + 64
    top = {"top": inset, "center": (SIZE[1] - height) // 2, "bottom": lower - height}[position]
    draw.rounded_rectangle((margin, top, far, top + height), radius=20, fill=panel + "e8")
    draw.rounded_rectangle((margin + 32, top + 17, margin + 96, top + 23), radius=3, fill=accent)
    for index, line in enumerate(lines):
        draw.text((margin + 36, top + 40 + line_height * index), line, font=font,
                  anchor="lt", fill="white")
    return Image.alpha_composite(result.convert("RGBA"), layer).convert("RGB")


def _render(base, title, channel, out, style):
    image = base.copy().convert("RGB")
    image = ImageEnhance.Color(image).enhance(1.18)
    image = ImageEnhance.Contrast(image).enhance(1.12)
    overlay = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    if style == "bold":
        for x in range(0, 760):
            alpha = int(205 * (1 - x / 760))
            draw.line((x, 0, x, 720), fill=(4, 9, 25, alpha))
        color, accent, y0 = (255, 255, 255, 255), (255, 205, 45, 255), 300
    elif style == "minimal":
        draw.rounded_rectangle((54, 430, 1226, 666), radius=28, fill=(5, 10, 20, 190))
        color, accent, y0 = (255, 255, 255, 255), (100, 225, 205, 255), 470
    else:
        draw.rectangle((0, 0, 1280, 720), fill=(5, 10, 28, 55))
        draw.rounded_rectangle((55, 400, 1225, 670), radius=22, fill=(5, 12, 30, 205))
        color, accent, y0 = (255, 255, 255, 255), (255, 205, 45, 255), 435
    font = _font(76 if style != "minimal" else 62, True, title)
    lines = _wrap(draw, title, font, 1080)
    line_height = 88 if style != "minimal" else 76
    for i, line in enumerate(lines):
        y = y0 + i * line_height
        draw.text((84, y), line, font=font, fill=color, stroke_width=3, stroke_fill=(0, 0, 0, 220))
    small = _font(30, False, channel)
    draw.text((84, 48), channel[:48], font=small, fill=accent)
    image = Image.alpha_composite(image.convert("RGBA"), overlay)
    image.convert("RGB").save(out, "JPEG", quality=94, optimize=True)
    return Path(out)


def thumbnail_words(title, script=None):
    """The short text a thumbnail carries: the script's packaging concept, else
    words from the hook that the title does not already say, else the title's
    first words. Two to four bold words, readable at phone size."""
    concepts = ((script or {}).get("packaging") or {}).get("thumbnails") or []
    for concept in concepts:
        if isinstance(concept, dict) and str(concept.get("text") or "").strip():
            return " ".join(str(concept["text"]).split()[:4])
    title_words = [w for w in str(title or "").split() if w.strip(".,!?")]
    hook = str((script or {}).get("hook") or "")
    seen = {w.casefold().strip(".,!?") for w in title_words}
    extra = [w for w in hook.split() if w.casefold().strip(".,!?") not in seen][:4]
    words = extra or title_words
    return " ".join(words[:4]) or "New Video"


def generate_variants(source_path, title, output_dir, channel="AI Studio", script=None):
    """Return three thumbnail file paths: bold, cinematic and minimal.

    The words on the thumbnail come from ``thumbnail_words`` (the script's
    packaging concept when present), never the full title."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    source = _source_frame(Path(source_path), output_dir)
    if not source.exists():
        raise FileNotFoundError(f"Thumbnail source not found: {source}")
    with Image.open(source) as opened:
        base = ImageOps.fit(opened.convert("RGB"), SIZE, method=Image.Resampling.LANCZOS)
    return [
        _render(base, thumbnail_words(title, script), channel, output_dir / f"thumbnail_{style}.jpg", style)
        for style in ("bold", "cinematic", "minimal")
    ]


def generate_topic_variants(title, script, output_dir, channel="AI Studio"):
    """Generate three topic-based AI backgrounds and compose readable thumbnails.

    Does not require a rendered or downloaded MP4. Uses the project's configured
    image provider and falls back to a clean graphic background if unavailable.
    """
    from core.images import generate_image

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    scenes = script.get("scenes") or script.get("sections") or []
    visual_hint = ""
    if scenes:
        visual_hint = str(scenes[0].get("image") or scenes[0].get("title") or "")[:300]
    variants = {
        "bold": "dramatic high contrast hero composition, strong subject on right, dark negative space on left",
        "cinematic": "cinematic atmospheric wide composition, dramatic lighting, depth and premium color grading",
        "minimal": "minimal elegant editorial composition, one clear symbolic object, uncluttered background",
    }
    outputs = []
    provider_available = os.getenv("STUDIO_LOCAL_THUMBNAILS", "").strip().lower() not in {"1", "true", "yes"}
    for style, direction in variants.items():
        background = output_dir / f"background_{style}.jpg"
        prompt = (
            "Create a premium YouTube thumbnail background, landscape 16:9. "
            f"Topic: {title}. Visual idea: {visual_hint}. Art direction: {direction}. "
            "Use a clear central subject and polished cinematic lighting. "
            "Do not include any text, letters, numbers, logos, watermark, or typography."
        )
        # One failed attempt means the provider is down or rate limited; do not
        # spend minutes retrying it for the remaining variants.
        generated = provider_available and generate_image(prompt, background, search_query=str(title))
        provider_available = bool(generated)
        if generated:
            with Image.open(background) as opened:
                base = ImageOps.fit(opened.convert("RGB"), SIZE, method=Image.Resampling.LANCZOS)
        else:
            # Reliable fallback: a designed gradient-like canvas, still independent of the MP4.
            base = Image.new("RGB", SIZE, (9, 18, 38))
            draw = ImageDraw.Draw(base)
            draw.ellipse((700, -180, 1450, 650), fill=(25, 70, 105))
            draw.ellipse((850, 120, 1320, 720), fill=(24, 42, 75))
        outputs.append(_render(base, thumbnail_words(title, script), channel,
                               output_dir / f"thumbnail_{style}.jpg", style))
    return outputs
