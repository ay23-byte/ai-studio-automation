"""Portrait layouts for the attributed bulletin, using only supplied text."""
from functools import lru_cache

from PIL import Image, ImageDraw

from core.fonts import load_font


@lru_cache(maxsize=64)
def _font(size, text):
    return load_font(size, True, text)


@lru_cache(maxsize=24)
def _lines(text, maximum, rows):
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    for size in range(maximum, 27, -3):
        font = _font(size, text)
        lines = []
        for word in text.split():
            current = f"{lines[-1]} {word}" if lines else word
            if lines and draw.textlength(current, font=font) <= 812:
                lines[-1] = current
            else:
                lines.append(word)
        if lines and len(lines) <= rows and all(draw.textlength(line, font=font) <= 812 for line in lines):
            return lines, size
    return None


def portrait(shot, progress):
    """Leave the lower caption rail clear. Fall back if the complete text cannot fit."""
    layout = shot.get("bulletin_layout")
    text = str(shot.get("on_screen_text") or "").strip()
    if layout not in {"lead", "detail", "report", "credits"} or not text:
        return None
    light = layout == "detail"
    bg, ink, accent = ("#f1eadc", "#142137", "#b33226") if light else (
        "#123342" if layout == "report" else "#0b1628", "#f9f4e9", "#ff865e")
    # Dark subtitle backing is part of the layout, not an overlay on the source copy.
    im = Image.new("RGB", (1080, 1920), "#0b1628")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 145, 1080, 1100), fill=bg)
    d.rectangle((96, 190, 106, 256), fill=accent)
    title = str(shot.get("title") or "News").upper()
    d.text((132, 195), title, font=_font(43, title), fill=ink)
    d.line((96, 294, 984, 294), fill="#547083", width=3)
    d.line((96, 294, 96+888*progress, 294), fill=accent, width=6)
    if layout == "credits":
        lines = text.split(" • ")
        if len(lines) != 2 or any(not _lines(line, 58, 1) for line in lines):
            return None
        for i, line in enumerate(lines):
            left = 100 + int(380*(1-min(1, progress*3/(1+i)))**3)
            y = 345 + i*166
            d.rounded_rectangle((left, y, left+880, y+142), 22, fill="#1d3750")
            d.text((left+30, y+32), line, fill=ink, font=_font(_lines(line, 58, 1)[1], line))
    else:
        fit = _lines(text, 86 if layout == "lead" else 64, 5 if layout == "lead" else 8)
        if not fit:
            return None
        lines, size = fit
        font = _font(size, text)
        step = int(size*1.3)
        top = 670 - (len(lines)*step)//2
        if layout == "lead":
            top = max(550, top)
        if top + len(lines)*step > 1060:
            return None
        for i, line in enumerate(lines):
            y = top + step*i
            phase = min(1, max(0, progress*3 - i/max(1, len(lines))))
            left = 120+int(140*(1-phase)**3)
            if i == min(len(lines)-1, int(progress*len(lines))):
                d.rectangle((87, y+10, 97, y+step-8), fill=accent)
            d.text((left, y), line, font=font, fill=ink)
    source = str(shot.get("source_label") or "")
    if source:
        publisher = _lines(source, 40, 1)
        if not publisher:
            return None
        d.text((100, 1415), source, font=_font(publisher[1], source), fill="#b5d6df")
    # Moving registration marks and a time rail show the remaining shot duration.
    for index in range(42):
        x = 100 + index*21
        length = 64 if index%5 == 0 else 30
        d.line((x, 1600, x, 1600-length), fill="#ff865e" if index/42 < progress else "#476279", width=5)
    im.info["rendered_copy"] = text
    return im
