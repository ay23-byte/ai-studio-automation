"""Studio-grade animated editorial graphics driven by the Visual Style Bible.

All figures, dates, labels, and source lines come exclusively from supplied
structured specifications — no values or historical claims are invented.
Supports both 16:9 (1920x1080) documentary/landscape and 9:16 (1080x1920)
Shorts/newsroom compositions, with script-aware Devanagari fallback and
deterministic eased animation.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
from pathlib import Path
from textwrap import wrap

from PIL import Image, ImageDraw

from core.ffmpeg_utils import ffmpeg_bin
from core.fonts import load_font as _core_load_font
from core.visual_style_bible import (
    clamp01,
    ease_in_out_cubic,
    ease_out_cubic,
    ease_out_quint,
    ensure_style,
    load_body_font,
    load_headline_font,
    load_mono_font,
    render_background,
)

W, H = 1920, 1080
# Legacy module-level defaults retained for callers importing constants directly.
BG = (14, 15, 20)
PANEL = (24, 26, 34)
WHITE = (242, 238, 230)
MUTED = (162, 166, 178)
RED = (204, 48, 46)
YELLOW = (212, 172, 106)
GRID = (52, 54, 66)

_SUPPORTED_KINDS = {
    "chart", "timeline", "document", "evidence", "callout",
    "infographic", "diagram", "map", "kpi", "counter",
    "comparison", "lower_third",
}


def _font(size, bold=False, text=""):
    """Script-aware font (backward-compatible helper)."""
    return _core_load_font(size, bold, text)


def _dims(size=None, vertical=False):
    if size is not None:
        return int(size[0]), int(size[1])
    return (1080, 1920) if vertical else (W, H)


def _scale(w, h):
    return min(w, h) / 1080.0


def _wrap_pixel(draw, text, font, max_width, max_lines=3):
    words = str(text or "").split()
    lines, current = [], ""
    for word in words:
        candidate = (current + " " + word).strip()
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if bbox[2] - bbox[0] > max_width and current:
            lines.append(current)
            current = word
            if len(lines) >= max_lines:
                break
        else:
            current = candidate
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def _format_num(val, prefix="", suffix=""):
    num = float(val)
    if abs(num) >= 1_000_000_000:
        core = f"{num / 1_000_000_000:,.2f}B"
    elif abs(num) >= 1_000_000:
        core = f"{num / 1_000_000:,.2f}M"
    elif abs(num) >= 100 and float(num).is_integer():
        core = f"{int(round(num)):,}"
    elif abs(num) >= 10 and abs(num - round(num)) < 1e-6:
        core = f"{int(round(num)):,}"
    elif abs(num - round(num)) < 1e-6:
        core = f"{int(round(num)):,}"
    else:
        core = f"{num:,.2f}"
    return f"{prefix}{core}{suffix}"


def _alpha_text(im, xy, text, font, rgb, alpha):
    """Draw genuinely translucent text via RGBA compositing (safe across Pillow versions)."""
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.text(xy, text, font=font, fill=(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(max(0, min(255, alpha)))))
    composited = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
    im.paste(composited)


def _alpha_rect(im, box, rgb, alpha):
    """Draw a genuinely translucent filled rectangle via RGBA compositing."""
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.rectangle(box, fill=(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(max(0, min(255, alpha)))))
    composited = Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")
    im.paste(composited)


def _nice_upper(val):
    """Round an axis maximum up to a clean editorial tick multiple (4 intervals)."""
    if val <= 0:
        return 1.0
    raw_step = val / 4.0
    mag = 10.0 ** math.floor(math.log10(raw_step))
    for mult in (1.0, 1.25, 1.5, 2.0, 2.5, 5.0, 10.0):
        step = mult * mag
        if step * 4.0 >= val:
            return step * 4.0
    return raw_step * 4.0


def _mix_rgb(c1, c2, t):
    u = clamp01(t)
    return tuple(int(round(c1[i] + (c2[i] - c1[i]) * u)) for i in range(3))


def _base(title, kicker, style=None, size=None, *, progress=1.0, source_line=""):
    """Create a style-bible editorial canvas with header, accent rule and footer."""
    s = ensure_style(style)
    w, h = _dims(size)
    sc = _scale(w, h)
    im = render_background(s, (w, h))
    draw = ImageDraw.Draw(im, "RGBA")

    margin = int(w * (0.068 if h > w else 0.058))
    top_y = int(h * (0.068 if h > w else 0.064))
    rule_reveal = ease_out_quint(clamp01(progress * 2.2))

    # Kicker chip / editorial marker line
    kicker_txt = str(kicker or "").upper()[:44]
    k_font = load_body_font(max(16, int(23 * sc)), kicker_txt, bold=True)
    bar_w = int(34 * sc)
    bar_y = top_y + int(12 * sc)
    draw.rectangle((margin, bar_y - int(2 * sc), margin + bar_w, bar_y + int(2 * sc)), fill=s["accent"])
    draw.text((margin + bar_w + int(14 * sc), top_y), kicker_txt, font=k_font, fill=s["accent"])

    # Display headline (serif for editorial/paper/economic themes, Devanagari-safe)
    title_str = str(title or "")[:90]
    t_size = int((50 if len(title_str) > 48 else 58) * sc)
    if h > w:
        t_size = int((46 if len(title_str) > 34 else 54) * sc)
    t_font = load_headline_font(max(24, t_size), title_str, style=s, bold=True)
    t_lines = _wrap_pixel(draw, title_str, t_font, w - margin * 2, max_lines=2)
    ty = top_y + int(42 * sc)
    for line in t_lines:
        draw.text((margin, ty), line, font=t_font, fill=s["ink"])
        ty += int(t_size * 1.18)

    # Animated hairline divider beneath header
    rule_y = ty + int(18 * sc)
    full_w = w - margin * 2
    draw.line((margin, rule_y, margin + full_w, rule_y), fill=(*s["grid"], 180), width=max(1, int(2 * sc)))
    if rule_reveal > 0:
        draw.line((margin, rule_y, margin + int(full_w * 0.24 * rule_reveal), rule_y),
                  fill=s["accent"], width=max(2, int(4 * sc)))

    # Optional understated source attribution footer
    if source_line:
        f_txt = str(source_line)[:125]
        f_font = load_body_font(max(14, int(19 * sc)), f_txt, bold=False)
        fy = h - int(h * (0.065 if h > w else 0.062))
        draw.line((margin, fy - int(14 * sc), w - margin, fy - int(14 * sc)),
                  fill=(*s["grid"], 130), width=1)
        draw.text((margin, fy), f_txt, font=f_font, fill=s["muted"])

    return im, draw


def _content_box(w, h, has_source=False):
    sc = _scale(w, h)
    margin = int(w * (0.068 if h > w else 0.058))
    top = int(h * (0.20 if h > w else 0.25))
    bottom = h - int(h * (0.12 if has_source else 0.095))
    if h > w:
        bottom = h - int(h * 0.16)
    return margin, top, w - margin, bottom, sc


def _parse_numeric_series(spec):
    labels = spec.get("labels") or []
    values = spec.get("values") or []
    if not isinstance(labels, list) or not isinstance(values, list) or not values or len(labels) != len(values):
        return None, None
    try:
        nums = [float(v) for v in values]
    except (TypeError, ValueError):
        return None, None
    if not all(math.isfinite(v) for v in nums):
        return None, None
    return [str(lbl) for lbl in labels], nums


def _bar_chart(spec, p, style=None, size=None):
    labels, values = _parse_numeric_series(spec)
    if labels is None:
        return None
    s = ensure_style(style)
    w, h = _dims(size)
    source = spec.get("source") or spec.get("citation") or ""
    im, d = _base(spec.get("title") or "Reported figures",
                  spec.get("unit") or spec.get("kicker") or "SOURCE DATA",
                  s, (w, h), progress=p,
                  source_line=(f"Source: {source}" if source else ""))
    x0, y0, x1, y1, sc = _content_box(w, h, bool(source))
    pad_left = int(125 * sc)
    l, t, r, b = x0 + pad_left, y0 + int(42 * sc), x1 - int(18 * sc), y1 - int(66 * sc)
    lo = min(0.0, min(values))
    hi = _nice_upper(max(values) * 1.04)
    hi = hi if hi != lo else lo + 1.0
    prefix = str(spec.get("prefix") or "")
    suffix = str(spec.get("suffix") or "")

    # Gridlines & tabular axis labels
    ax_font = load_mono_font(max(14, int(19 * sc)))
    for k in range(5):
        frac = k / 4.0
        yy = b - frac * (b - t)
        val = lo + frac * (hi - lo)
        d.line((l, yy, r, yy), fill=(*s["grid"], 145 if k > 0 else 255),
               width=max(1, int((2 if k == 0 else 1) * sc)))
        lbl = _format_num(val, prefix, "")
        bbox = d.textbbox((0, 0), lbl, font=ax_font)
        d.text((l - (bbox[2] - bbox[0]) - int(16 * sc), int(yy - (bbox[3] - bbox[1]) / 2)),
               lbl, font=ax_font, fill=s["muted"])

    # Animated bars with staggered quint easing & subtle highlight cap
    n = len(values)
    slot = (r - l) / max(n, 1)
    bar_pad = slot * (0.18 if n <= 6 else 0.14)
    val_font = load_body_font(max(15, int(23 * sc)), bold=True)
    lbl_font = load_body_font(max(14, int(20 * sc)), bold=False)
    peak_idx = values.index(max(values))

    for i, (label, val) in enumerate(zip(labels, values)):
        delay = i * (0.45 / max(n, 1))
        local_p = ease_out_quint(clamp01((p - delay) / max(0.25, 1.0 - delay)))
        bx0 = l + i * slot + bar_pad
        bx1 = l + (i + 1) * slot - bar_pad
        zero_y = b - (0.0 - lo) / (hi - lo) * (b - t)
        target_y = b - (val - lo) / (hi - lo) * (b - t)
        cy = zero_y + (target_y - zero_y) * local_p
        top_rect, bot_rect = min(cy, zero_y), max(cy, zero_y)
        is_peak = (i == peak_idx)
        fill_col = s["accent"] if is_peak else _mix_rgb(s["secondary"], s["panel_alt"], 0.25 if i % 2 else 0.0)
        if bot_rect - top_rect >= 2:
            d.rounded_rectangle((int(bx0), int(top_rect), int(bx1), int(bot_rect)),
                                radius=max(3, int(6 * sc)), fill=fill_col)
            # Crisp editorial top cap line
            cap_col = s["ink"] if is_peak else s["secondary"]
            d.line((int(bx0), int(top_rect), int(bx1), int(top_rect)),
                   fill=cap_col, width=max(2, int(3 * sc)))
        if local_p > 0.35:
            shown_val = val if local_p > 0.97 else val * local_p
            vt = _format_num(shown_val, prefix, suffix)
            vbox = d.textbbox((0, 0), vt, font=val_font)
            vw = vbox[2] - vbox[0]
            tx = int((bx0 + bx1 - vw) / 2)
            ty = int(max(t - int(36 * sc), top_rect - int(36 * sc)))
            d.text((tx, ty), vt, font=val_font, fill=s["ink"] if is_peak else s["secondary"])
        ltxt = str(label)[:16]
        lbox = d.textbbox((0, 0), ltxt, font=lbl_font)
        d.text((int((bx0 + bx1 - (lbox[2] - lbox[0])) / 2), b + int(16 * sc)),
               ltxt, font=lbl_font, fill=s["muted"])
    return im


def _line_chart(spec, p, style=None, size=None, *, fill_area=True):
    """Animated economic growth / trend line & shaded area curve."""
    labels, values = _parse_numeric_series(spec)
    if labels is None or len(values) < 2:
        return None
    s = ensure_style(style)
    w, h = _dims(size)
    source = spec.get("source") or spec.get("citation") or ""
    im, d = _base(spec.get("title") or "Historical trend",
                  spec.get("unit") or spec.get("kicker") or "GROWTH CURVE",
                  s, (w, h), progress=p,
                  source_line=(f"Source: {source}" if source else ""))
    x0, y0, x1, y1, sc = _content_box(w, h, bool(source))
    pad_left = int(125 * sc)
    l, t, r, b = x0 + pad_left, y0 + int(56 * sc), x1 - int(48 * sc), y1 - int(66 * sc)
    lo = min(0.0, min(values)) if spec.get("zero_baseline", True) else min(values) * 0.92
    hi = _nice_upper(max(values) * 1.06)
    hi = hi if hi != lo else lo + 1.0
    prefix = str(spec.get("prefix") or "")
    suffix = str(spec.get("suffix") or "")

    # Background grid
    ax_font = load_mono_font(max(14, int(19 * sc)))
    for k in range(5):
        frac = k / 4.0
        yy = b - frac * (b - t)
        val = lo + frac * (hi - lo)
        d.line((l, yy, r, yy), fill=(*s["grid"], 140 if k > 0 else 255),
               width=max(1, int((2 if k == 0 else 1) * sc)))
        lbl = _format_num(val, prefix, "")
        bbox = d.textbbox((0, 0), lbl, font=ax_font)
        d.text((l - (bbox[2] - bbox[0]) - int(16 * sc), int(yy - (bbox[3] - bbox[1]) / 2)),
               lbl, font=ax_font, fill=s["muted"])

    # Compute screen coordinates
    n = len(values)
    pts = []
    for i, val in enumerate(values):
        px = l + (r - l) * (i / max(n - 1, 1))
        py = b - (val - lo) / (hi - lo) * (b - t)
        pts.append((px, py))

    # Optional highlighted era band behind the curve
    era = spec.get("highlight_era")
    if isinstance(era, dict) and n >= 2:
        try:
            si = max(0, min(n - 1, int(era.get("start_index", 0))))
            ei = max(si, min(n - 1, int(era.get("end_index", n - 1))))
            ex0, ex1 = pts[si][0], pts[ei][0]
            wash = (*s["accent"][:3], 34)
            _alpha_rect(im, (int(ex0), int(t), int(ex1), int(b)), s["accent"][:3], 34)
            d = ImageDraw.Draw(im, "RGBA")
            e_lbl = str(era.get("label") or "")[:32]
            if e_lbl:
                ef = load_body_font(max(14, int(18 * sc)), e_lbl, bold=True)
                d.text((ex0 + int(10 * sc), t + int(8 * sc)), e_lbl.upper(), font=ef, fill=s["accent"])
        except (TypeError, ValueError):
            pass

    # Progressive reveal along X using smooth ease_in_out_cubic
    reveal = ease_out_cubic(clamp01(p * 1.15))
    max_x = l + (r - l) * reveal
    visible = []
    for i, (px, py) in enumerate(pts):
        if px <= max_x:
            visible.append((px, py))
        elif i > 0 and visible:
            prev_x, prev_y = pts[i - 1]
            span = max(px - prev_x, 1e-6)
            frac = clamp01((max_x - prev_x) / span)
            visible.append((prev_x + (px - prev_x) * frac, prev_y + (py - prev_y) * frac))
            break

    # Shaded translucent area under curve (true RGBA composite)
    if fill_area and len(visible) >= 2:
        poly = [(visible[0][0], b)] + visible + [(visible[-1][0], b)]
        area_layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ImageDraw.Draw(area_layer).polygon(poly, fill=(*s["accent"][:3], 48))
        im.paste(Image.alpha_composite(im.convert("RGBA"), area_layer).convert("RGB"))
        d = ImageDraw.Draw(im, "RGBA")

    # Crisp thick polyline
    if len(visible) >= 2:
        d.line(visible, fill=s["accent"], width=max(3, int(6 * sc)), joint="curve")

    # Data nodes + labels
    lbl_font = load_body_font(max(14, int(20 * sc)), bold=False)
    val_font = load_body_font(max(14, int(21 * sc)), bold=True)
    step_lbl = 1 if n <= 8 else math.ceil(n / 7)
    for i, (px, py) in enumerate(pts):
        if i % step_lbl == 0 or i == n - 1:
            lt = str(labels[i])[:12]
            lb = d.textbbox((0, 0), lt, font=lbl_font)
            d.text((int(px - (lb[2] - lb[0]) / 2), b + int(16 * sc)), lt, font=lbl_font, fill=s["muted"])
        if px <= max_x + 1e-3:
            d.ellipse((px - 7 * sc, py - 7 * sc, px + 7 * sc, py + 7 * sc),
                      fill=s["bg"], outline=s["accent"], width=max(2, int(3 * sc)))
            if i == 0 or i == n - 1 or (n <= 7 and i % step_lbl == 0):
                vt = _format_num(values[i], prefix, suffix)
                vb = d.textbbox((0, 0), vt, font=val_font)
                tx = int(px - (vb[2] - vb[0]) / 2)
                if i == 0:
                    tx = max(tx, int(l + 10 * sc))
                d.text((tx, int(py - max(38 * sc, vb[3] + 9 * sc + 5))),
                       vt, font=val_font, fill=s["ink"])

    # Glowing live head marker at the leading point
    if visible:
        hx, hy = visible[-1]
        ring = int(16 * sc + 6 * sc * math.sin(p * math.pi * 4))
        d.ellipse((hx - ring, hy - ring, hx + ring, hy + ring), outline=(*s["accent"][:3], 150), width=max(2, int(3 * sc)))
        d.ellipse((hx - 8 * sc, hy - 8 * sc, hx + 8 * sc, hy + 8 * sc), fill=s["ink"], outline=s["accent"], width=max(2, int(3 * sc)))
    return im


def _donut_chart(spec, p, style=None, size=None):
    """Animated donut/pie share visualization with center KPI callout & legend."""
    labels, values = _parse_numeric_series(spec)
    if labels is None:
        return None
    pos_pairs = [(lbl, max(0.0, v)) for lbl, v in zip(labels, values)]
    total = sum(v for _, v in pos_pairs)
    if total <= 0:
        return None
    s = ensure_style(style)
    w, h = _dims(size)
    source = spec.get("source") or spec.get("citation") or ""
    im, d = _base(spec.get("title") or "Distribution",
                  spec.get("unit") or spec.get("kicker") or "BREAKDOWN",
                  s, (w, h), progress=p,
                  source_line=(f"Source: {source}" if source else ""))
    x0, y0, x1, y1, sc = _content_box(w, h, bool(source))
    vertical = h > w
    palette = [
        s["accent"], s["secondary"], s["positive"],
        _mix_rgb(s["accent"], s["ink"], 0.45),
        _mix_rgb(s["secondary"], s["muted"], 0.4),
        s["muted"],
    ]

    if vertical:
        cx, cy = w // 2, int(y0 + (y1 - y0) * 0.34)
        rad = int(min(w * 0.34, (y1 - y0) * 0.28))
    else:
        cx, cy = int(x0 + (x1 - x0) * 0.32), (y0 + y1) // 2
        rad = int(min((y1 - y0) * 0.42, (x1 - x0) * 0.24))
    thickness = max(24, int(rad * 0.34))
    bbox = (cx - rad, cy - rad, cx + rad, cy + rad)

    # Background ring
    d.arc(bbox, 0, 360, fill=(*s["grid"], 140), width=thickness)

    sweep = 360.0 * ease_out_quint(clamp01(p * 1.15))
    start_angle = -90.0
    drawn = 0.0
    for i, (_lbl, val) in enumerate(pos_pairs):
        share_deg = (val / total) * 360.0
        if drawn >= sweep:
            break
        seg = min(share_deg, sweep - drawn)
        if seg > 0.5:
            col = palette[i % len(palette)]
            d.arc(bbox, start_angle + drawn, start_angle + drawn + seg - 1.2, fill=col, width=thickness)
        drawn += share_deg

    # Center KPI callout
    center_lbl = str(spec.get("center_label") or "TOTAL").upper()[:16]
    sweep_p = ease_out_quint(clamp01(p * 1.15))
    center_val = _format_num(total if sweep_p > 0.97 else total * sweep_p,
                             str(spec.get("prefix") or ""), str(spec.get("suffix") or ""))
    cv_font = load_headline_font(max(24, int(52 * sc)), center_val, style=s, bold=True)
    cl_font = load_body_font(max(14, int(20 * sc)), center_lbl, bold=True)
    cb = d.textbbox((0, 0), center_val, font=cv_font)
    lb = d.textbbox((0, 0), center_lbl, font=cl_font)
    d.text((cx - (cb[2] - cb[0]) // 2, cy - int(34 * sc)), center_val, font=cv_font, fill=s["ink"])
    d.text((cx - (lb[2] - lb[0]) // 2, cy + int(24 * sc)), center_lbl, font=cl_font, fill=s["muted"])

    # Legend
    lx = x0 + int(30 * sc) if vertical else int(x0 + (x1 - x0) * 0.60)
    ly = int(cy + rad + 52 * sc) if vertical else y0 + int(((y1 - y0) - len(pos_pairs) * 68 * sc) / 2)
    lg_font = load_body_font(max(16, int(26 * sc)), bold=False)
    pct_font = load_mono_font(max(15, int(24 * sc)))
    for i, (lbl, val) in enumerate(pos_pairs[:6]):
        row_p = ease_out_cubic(clamp01(p * 1.6 - i * 0.14))
        if row_p <= 0:
            continue
        col = palette[i % len(palette)]
        pct = f"{val / total * 100:.1f}%"
        oy = int(ly + i * 68 * sc + (1.0 - row_p) * 18 * sc)
        d.rounded_rectangle((lx, oy + int(6 * sc), lx + int(22 * sc), oy + int(28 * sc)),
                            radius=4, fill=(*col[:3], int(255 * row_p)))
        d.text((lx + int(36 * sc), oy), lbl[:24], font=lg_font, fill=(*s["ink"][:3], int(255 * row_p)))
        pb = d.textbbox((0, 0), pct, font=pct_font)
        rx = x1 - int(20 * sc)
        d.text((rx - (pb[2] - pb[0]), oy + int(2 * sc)), pct, font=pct_font, fill=(*s["secondary"][:3], int(255 * row_p)))
    return im


def _kpi_counter(spec, p, style=None, size=None):
    """Giant animated editorial numeric counter with trend delta badge."""
    try:
        target = float(spec.get("value"))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(target):
        return None
    s = ensure_style(style)
    w, h = _dims(size)
    source = spec.get("source") or spec.get("citation") or ""
    im, d = _base(spec.get("title") or "Key figure",
                  spec.get("kicker") or "MEASURED STATISTIC",
                  s, (w, h), progress=p,
                  source_line=(f"Source: {source}" if source else ""))
    x0, y0, x1, y1, sc = _content_box(w, h, bool(source))
    eased = ease_out_quint(clamp01(p * 1.15))
    current = target if eased > 0.97 else target * eased
    txt = _format_num(current, str(spec.get("prefix") or ""), str(spec.get("suffix") or ""))
    num_font = load_headline_font(max(48, int((156 if h <= w else 128) * sc)), txt, style=s, bold=True)
    cy = int(y0 + (y1 - y0) * 0.38)
    nb = d.textbbox((0, 0), txt, font=num_font)
    num_h = nb[3] - nb[1]
    nx = (w - (nb[2] - nb[0])) // 2
    d.text((nx, cy - num_h // 2 - nb[1]), txt, font=num_font, fill=s["accent"])

    # Animated underline rule with generous vertical clearance beneath serif baseline
    bar_w = int(min(w * 0.48, (x1 - x0) * 0.65) * eased)
    by = cy + num_h // 2 + int(42 * sc)
    d.rectangle((w // 2 - bar_w // 2, by, w // 2 + bar_w // 2, by + max(4, int(6 * sc))), fill=s["secondary"])

    sub = str(spec.get("subtitle") or spec.get("label") or "")[:90]
    if sub:
        sf = load_body_font(max(18, int(34 * sc)), sub, bold=False)
        sb = d.textbbox((0, 0), sub, font=sf)
        d.text(((w - (sb[2] - sb[0])) // 2, by + int(30 * sc)), sub, font=sf, fill=s["ink"])

    delta = str(spec.get("delta") or "").strip()
    if delta and eased > 0.4:
        is_neg = delta.startswith("-")
        badge_col = s["negative"] if is_neg else s["positive"]
        df = load_body_font(max(16, int(24 * sc)), delta, bold=True)
        db = d.textbbox((0, 0), delta, font=df)
        bw, bh = db[2] - db[0] + int(42 * sc), db[3] - db[1] + int(22 * sc)
        bx, btop = (w - bw) // 2, by + int(94 * sc)
        d.rounded_rectangle((bx, btop, bx + bw, btop + bh), radius=bh // 2,
                            fill=(*badge_col[:3], 42), outline=badge_col, width=2)
        d.text((bx + int(21 * sc), btop + int(8 * sc)), delta, font=df, fill=badge_col)
    return im


def _comparison_chart(spec, p, style=None, size=None):
    """Split-screen editorial comparison of two verified subjects/figures."""
    left, right = spec.get("left"), spec.get("right")
    if not isinstance(left, dict) or not isinstance(right, dict):
        return None
    s = ensure_style(style)
    w, h = _dims(size)
    source = spec.get("source") or spec.get("citation") or ""
    im, d = _base(spec.get("title") or "Comparison",
                  spec.get("kicker") or "SIDE-BY-SIDE",
                  s, (w, h), progress=p,
                  source_line=(f"Source: {source}" if source else ""))
    x0, y0, x1, y1, sc = _content_box(w, h, bool(source))
    vertical = h > w
    gap = int(34 * sc)
    if vertical:
        # Keep verified numbers fixed while the bars animate.
        half_h = (y1 - y0 - gap) // 2
        boxes = [(x0, y0, x1, y0 + half_h), (x0, y0 + half_h + gap, x1, y1)]
    else:
        half_w = (x1 - x0 - gap) // 2
        boxes = [(x0, y0 + int(20 * sc), x0 + half_w, y1 - int(20 * sc)),
                 (x0 + half_w + gap, y0 + int(20 * sc), x1, y1 - int(20 * sc))]

    # Proportional visual bar comparing numeric left/right values when available
    nums = []
    for item in (left, right):
        try:
            nums.append(max(0.0, float(item.get("value"))))
        except (TypeError, ValueError):
            nums.append(None)
    max_num = max([n for n in nums if n is not None], default=0.0)
    eased = ease_out_quint(clamp01(p * 1.15))
    colors = (s["secondary"], s["accent"])
    for idx, (item, box, accent, num_val) in enumerate(zip((left, right), boxes, colors, nums)):
        bx0, by0, bx1, by1 = box
        d.rounded_rectangle(box, radius=int(14 * sc), fill=(*s["panel"], 235),
                            outline=(*s["grid"], 200), width=2)
        d.rectangle((bx0, by0, bx1, by0 + max(6, int(9 * sc))), fill=accent)
        lbl = str(item.get("label") or f"Option {idx + 1}")[:40]
        lf = load_body_font(max(16, int(26 * sc)), lbl, bold=True)
        d.text((bx0 + int(34 * sc), by0 + int(36 * sc)), lbl.upper(), font=lf, fill=accent)

        val_raw = item.get("value", "")
        if num_val is not None:
            disp_val = float(val_raw)
            val_txt = _format_num(disp_val, str(item.get("prefix") or ""), str(item.get("suffix") or ""))
        else:
            val_txt = str(val_raw)[:28]
        vf = load_headline_font(max(32, int(86 * sc)), val_txt, style=s, bold=True)
        d.text((bx0 + int(34 * sc), by0 + int(104 * sc)), val_txt, font=vf, fill=s["ink"])

        note = str(item.get("note") or item.get("subtitle") or "")[:140]
        if note:
            nf = load_body_font(max(16, int(26 * sc)), note, bold=False)
            ny = by0 + int(226 * sc)
            for line in _wrap_pixel(d, note, nf, bx1 - bx0 - int(68 * sc), max_lines=3):
                d.text((bx0 + int(34 * sc), ny), line, font=nf, fill=s["muted"])
                ny += int(36 * sc)

        if num_val is not None and max_num > 0:
            bar_x0, bar_x1 = bx0 + int(34 * sc), bx1 - int(34 * sc)
            bar_y = by1 - int(66 * sc)
            bar_h = max(14, int(22 * sc))
            d.rounded_rectangle((bar_x0, bar_y, bar_x1, bar_y + bar_h),
                                radius=bar_h // 2, fill=(*s["grid"], 140))
            fill_w = int((bar_x1 - bar_x0) * (num_val / max_num) * eased)
            if fill_w > bar_h // 2:
                d.rounded_rectangle((bar_x0, bar_y, bar_x0 + fill_w, bar_y + bar_h),
                                    radius=bar_h // 2, fill=accent)
    return im


def _chart(spec, p, style=None, size=None):
    """Route chart_spec to the requested editorial chart form."""
    if not isinstance(spec, dict):
        return None
    ctype = str(spec.get("chart_type") or spec.get("type") or "bar").strip().lower()
    if ctype in {"line", "growth", "trend"}:
        return _line_chart(spec, p, style=style, size=size, fill_area=False)
    if ctype == "area":
        return _line_chart(spec, p, style=style, size=size, fill_area=True)
    if ctype in {"donut", "pie", "share"}:
        return _donut_chart(spec, p, style=style, size=size)
    if ctype in {"comparison", "compare", "split"}:
        return _comparison_chart(spec, p, style=style, size=size)
    if ctype in {"kpi", "counter", "stat"}:
        return _kpi_counter(spec, p, style=style, size=size)
    return _bar_chart(spec, p, style=style, size=size)


def _timeline(events, p, title, style=None, size=None, *, source_line=""):
    """Chronological editorial timeline with large animated historical dates."""
    if not isinstance(events, list) or not events:
        return None
    items = [e for e in events if isinstance(e, dict)]
    if not items:
        return None
    s = ensure_style(style)
    w, h = _dims(size)
    im, d = _base(title or "Timeline", "CHRONOLOGY", s, (w, h), progress=p, source_line=source_line)
    x0, y0, x1, y1, sc = _content_box(w, h, bool(source_line))
    eased = ease_in_out_cubic(clamp01(p * 1.1))
    vertical = h > w

    # Subtle right-aligned date badge — never collides with headline
    active_idx = min(len(items) - 1, int(eased * len(items)))
    active_date = str(items[active_idx].get("date") or items[active_idx].get("year") or "")[:12]
    if active_date:
        wm_font = load_headline_font(max(36, int(72 * sc)), active_date, style=s, bold=True)
        wb = d.textbbox((0, 0), active_date, font=wm_font)
        wy = int(h * (0.14 if h > w else 0.056))
        _alpha_text(im, (w - x0 - (wb[2] - wb[0]), wy),
                    active_date, wm_font, s["accent"][:3], 82)
        d = ImageDraw.Draw(im, "RGBA")

    if vertical:
        spine_x = x0 + int(64 * sc)
        top_s, bot_s = y0 + int(154 * sc), y1 - int(154 * sc)
        d.line((spine_x, top_s, spine_x, bot_s), fill=(*s["grid"], 200), width=max(2, int(4 * sc)))
        d.line((spine_x, top_s, spine_x, top_s + (bot_s - top_s) * eased),
               fill=s["accent"], width=max(3, int(6 * sc)))
        step = (bot_s - top_s) / max(len(items) - 1, 1)
        for i, e in enumerate(items):
            yy = top_s + (step * i if len(items) > 1 else (bot_s - top_s) / 2)
            active = eased >= (i / max(len(items), 1))
            col = s["accent"] if active else s["muted"]
            r = int(14 * sc)
            d.ellipse((spine_x - r, yy - r, spine_x + r, yy + r), fill=col, outline=s["bg"], width=3)
            date_txt = str(e.get("date") or e.get("year") or f"Event {i + 1}")[:24]
            lbl_txt = str(e.get("label") or e.get("event") or e.get("title") or "")[:64]
            card_h = min(int(108 * sc), int(step * 0.44))
            left = spine_x + int(30 * sc)
            d.rounded_rectangle((left, yy - card_h, x1, yy + card_h),
                                radius=int(18 * sc), fill=s["panel_alt"],
                                outline=col, width=max(2, int(3 * sc)))
            df = load_headline_font(max(18, int(40 * sc)), date_txt, style=s, bold=True)
            lf = load_body_font(max(16, int(34 * sc)), lbl_txt, bold=False)
            tx = left + int(28 * sc)
            d.text((tx, yy - int(66 * sc)), date_txt, font=df, fill=col)
            for line_no, line in enumerate(_wrap_pixel(d, lbl_txt, lf, x1 - tx - int(12 * sc), 2)):
                d.text((tx, yy + int((line_no * 40 - 8) * sc)), line, font=lf,
                       fill=s["ink"] if active else s["muted"])
        return im

    # Landscape horizontal spine with alternating editorial cards
    cy = (y0 + y1) // 2 + int(10 * sc)
    sx0, sx1 = x0 + int(90 * sc), x1 - int(90 * sc)
    d.line((sx0, cy, sx1, cy), fill=(*s["grid"], 200), width=max(3, int(5 * sc)))
    d.line((sx0, cy, sx0 + (sx1 - sx0) * eased, cy), fill=s["accent"], width=max(4, int(7 * sc)))

    card_w = min(int(360 * sc), max(int(210 * sc), int((sx1 - sx0) / max(len(items) - 0.3, 1) * 1.15)))
    for i, e in enumerate(items):
        px = sx0 + (sx1 - sx0) * (i / max(len(items) - 1, 1)) if len(items) > 1 else (sx0 + sx1) / 2
        active = eased >= (i / max(len(items), 1))
        col = s["accent"] if active else s["grid"]
        is_current = (i == active_idx)
        above = (i % 2 == 0)
        stem_len = int(96 * sc)
        sy = cy - stem_len if above else cy + stem_len
        d.line((px, cy, px, sy), fill=col, width=max(2, int(3 * sc)))
        r = int((18 if is_current else 13) * sc)
        if is_current:
            d.ellipse((px - r - 8, cy - r - 8, px + r + 8, cy + r + 8), outline=(*s["accent"][:3], 140), width=2)
        d.ellipse((px - r, cy - r, px + r, cy + r), fill=s["accent"] if active else s["bg"],
                  outline=s["ink"] if active else s["muted"], width=3)

        cx0 = max(x0, min(x1 - card_w, int(px - card_w / 2)))
        cy0 = sy - int(146 * sc) if above else sy + int(10 * sc)
        cy1 = cy0 + int(136 * sc)
        d.rounded_rectangle((cx0, cy0, cx0 + card_w, cy1), radius=int(10 * sc),
                            fill=(*s["panel"], 238),
                            outline=s["accent"] if is_current else (*s["grid"], 200),
                            width=3 if is_current else 2)
        date_txt = str(e.get("date") or e.get("year") or f"Event {i + 1}")[:22]
        lbl_txt = str(e.get("label") or e.get("event") or e.get("title") or "")[:68]
        df = load_headline_font(max(18, int(28 * sc)), date_txt, style=s, bold=True)
        lf = load_body_font(max(15, int(20 * sc)), lbl_txt, bold=False)
        d.text((cx0 + int(18 * sc), cy0 + int(14 * sc)), date_txt, font=df,
               fill=s["accent"] if active else s["muted"])
        ly = cy0 + int(56 * sc)
        for line in _wrap_pixel(d, lbl_txt, lf, card_w - int(36 * sc), max_lines=2):
            d.text((cx0 + int(18 * sc), ly), line, font=lf, fill=s["ink"] if active else s["muted"])
            ly += int(27 * sc)
    return im


def _evidence(text, p, title, style=None, size=None, *, source_line=""):
    """Editorial document/evidence reveal with animated highlighter sweep."""
    if not text:
        return None
    s = ensure_style(style)
    w, h = _dims(size)
    im, d = _base(title or "Key evidence", "ON-SCREEN EVIDENCE", s, (w, h),
                  progress=p, source_line=source_line)
    x0, y0, x1, y1, sc = _content_box(w, h, bool(source_line))
    eased = ease_out_cubic(clamp01(p * 1.15))

    # Document folio container with editorial left quote rail
    doc_top = y0 + int(34 * sc)
    doc_bot = y1 - int(34 * sc)
    d.rounded_rectangle((x0, doc_top, x1, doc_bot), radius=int(12 * sc),
                        fill=(*s["panel"], 235), outline=(*s["grid"], 210), width=2)
    d.rectangle((x0, doc_top, x0 + max(8, int(10 * sc)), doc_bot), fill=s["accent"])

    font_size = max(24, int((40 if h > w else 44) * sc))
    ef = load_headline_font(font_size, str(text), style=s, bold=True)
    lines = _wrap_pixel(d, str(text), ef, (x1 - x0) - int(110 * sc), max_lines=5)
    total_h = len(lines) * int(font_size * 1.55)
    yy = (doc_top + doc_bot - total_h) // 2

    shown_count = max(1, math.ceil(len(lines) * eased))
    for i, line in enumerate(lines[:shown_count]):
        line_p = clamp01((eased * len(lines)) - i)
        if i == 0:
            # Animated editorial highlighter wash on lead statement
            lb = d.textbbox((0, 0), line, font=ef)
            hw = int((lb[2] - lb[0] + int(24 * sc)) * ease_out_quint(line_p))
            d.rounded_rectangle((x0 + int(44 * sc), yy - int(6 * sc),
                                 x0 + int(44 * sc) + hw, yy + int(font_size * 1.24)),
                                radius=4, fill=s.get("highlight_wash", (*s["accent"], 52)))
        alpha = int(255 * clamp01(line_p * 1.6))
        d.text((x0 + int(56 * sc), yy), line, font=ef, fill=(*s["ink"][:3], alpha))
        yy += int(font_size * 1.55)
    if p == 1:
        im.info["rendered_copy"] = " ".join(lines[:shown_count])
    return im


def _lower_third(spec, p, style=None, size=None):
    """Editorial lower-third name/location/date card."""
    name = str(spec.get("name") or spec.get("title") or "").strip()
    if not name:
        return None
    role = str(spec.get("role") or spec.get("subtitle") or "").strip()
    meta = str(spec.get("meta") or spec.get("date") or "").strip()
    s = ensure_style(style)
    w, h = _dims(size)
    im = render_background(s, (w, h))
    d = ImageDraw.Draw(im, "RGBA")
    sc = _scale(w, h)
    eased = ease_out_quint(clamp01(p * 1.4))
    margin = int(w * 0.065)
    card_w = int(min(w - margin * 2, (980 if h <= w else 880) * sc) * eased)
    card_h = int(170 * sc)
    top = h - int(h * (0.24 if h > w else 0.22))
    if card_w > 40:
        d.rounded_rectangle((margin, top, margin + card_w, top + card_h), radius=int(8 * sc),
                            fill=(*s["panel"], 242), outline=(*s["grid"], 200), width=2)
        d.rectangle((margin, top, margin + max(8, int(10 * sc)), top + card_h), fill=s["accent"])
    if eased > 0.35:
        nf = load_headline_font(max(24, int(44 * sc)), name, style=s, bold=True)
        d.text((margin + int(34 * sc), top + int(24 * sc)), name[:48], font=nf, fill=s["ink"])
        if role:
            rf = load_body_font(max(16, int(26 * sc)), role, bold=False)
            d.text((margin + int(34 * sc), top + int(86 * sc)), role[:68], font=rf, fill=s["secondary"])
        if meta:
            mf = load_mono_font(max(14, int(20 * sc)), meta)
            d.text((margin + int(34 * sc), top + int(126 * sc)), meta[:48], font=mf, fill=s["muted"])
    return im


def _write_graphic_provenance(path, graphic_kind, source_text="", source_refs=None, style_id="", *, rendered_title="", engine="", rendered_copy="", osm_nodes=()):
    """Record project ownership and font terms for every locally rendered graphic."""
    media = Path(path)
    payload = {
        "provider": "LabLens/AI Studio local graphic renderer",
        "asset_type": "programmatic_graphic",
        "ai_generated": False,
        "graphic_kind": str(graphic_kind or "documentary_graphic"),
        "style_theme": style_id or "dark_cinematic_editorial",
        "licence": "Project-created original graphic",
        "font_licence": "SIL Open Font License 1.1 (Noto Sans / Noto Sans Devanagari); Bitstream Vera/DejaVu serif where installed",
        "font_licence_url": "https://openfontlicense.org",
        "font_attribution": "Typeface: Noto Sans, © The Noto Project Authors, SIL OFL 1.1; DejaVu Serif, Bitstream/DejaVu license.",
        "attribution_required": False,
        "source_text": str(source_text or "")[:1200],
        "source_refs": list(source_refs or []),
        "human_fact_check_required": True,
    }
    if osm_nodes:
        payload.update(osm_nodes=list(osm_nodes), attribution_required=True,
                       attribution_text="© OpenStreetMap contributors · https://www.openstreetmap.org/copyright")
    if engine:
        payload["motion_engine"] = engine
    if rendered_copy:
        payload["description"] = rendered_copy[:1200]
    if rendered_title:
        # Only titles supplied to the drawing routine are asset metadata.
        # The search prompt in source_text is not evidence of a visual match.
        payload["title"] = str(rendered_title)[:160]
    media.with_suffix(media.suffix + ".source.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def render_graphic_scene(shot, duration, build_dir, scene_id, *, style=None, vertical=False):
    """Render one animated editorial graphic clip for the storyboard beat."""
    kind = str(shot.get("visual_type") or "").lower()
    resolved_style = ensure_style(
        style or shot.get("style_bible"),
        topic=str(shot.get("title") or shot.get("subject") or ""),
        pipeline="shorts" if vertical else "documentary",
    )
    if kind == "map":
        from core.map_scene import render_map_scene, places_for_shot
        out = render_map_scene(shot, duration, build_dir, scene_id,
                               style=resolved_style, vertical=vertical)
        if out:
            _write_graphic_provenance(
                out, "map", shot.get("title") or shot.get("visual_prompt") or "",
                shot.get("source_refs") or [], style_id=resolved_style["theme_id"],
                osm_nodes=[p["osm_id"] for p in places_for_shot(shot)[0] if p.get("osm_id")],
            )
        return out
    if kind not in _SUPPORTED_KINDS:
        return None
    transformer = (vertical and kind == "diagram" and shot.get("diagram_type") == "transformer"
                   and shot.get("transformer_view") in ("windings", "flux", "induction", "primary", "ratio"))
    if not transformer and os.getenv("STUDIO_MOTION_ENGINE", "native") != "native":
        from core.browser_motion import render
        try:
            motion = render(shot, float(duration), build_dir, scene_id, vertical)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
            print(f"WARNING: browser motion failed for {scene_id}. Trying native graphics. {exc}")
            motion = None
        if motion:
            out, engine = motion
            title = (shot.get("comparison_spec") if kind == "comparison" else shot).get("title")
            _write_graphic_provenance(out, kind, title, shot.get("source_refs") or [],
                                      style_id=resolved_style["theme_id"], rendered_title=title, engine=engine)
            return out
    chart = shot.get("chart_spec")
    events = shot.get("timeline_events") or []
    text = shot.get("on_screen_text") or ""
    kpi = shot.get("kpi_spec")
    comp = shot.get("comparison_spec")
    lt = shot.get("lower_third_spec")
    if not transformer and not any((isinstance(chart, dict), events, text, isinstance(kpi, dict),
                isinstance(comp, dict), isinstance(lt, dict))):
        return None

    size = _dims(vertical=vertical)
    # Spread the bounded animation samples across the entire measured voice slot.
    # A fixed 24 fps input truncated every slot longer than ten seconds.
    seconds = float(duration)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Graphic duration must be finite and positive")
    output_frames = max(1, round(seconds * 30))
    seconds = output_frames / 30
    count = min(240, max(1, math.ceil(seconds * 24)))
    Path(build_dir).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build_dir, prefix="graphic-") as temp:
        root = Path(temp)
        source_line = str(shot.get("source_label") or "")
        for i in range(count):
            p = (i + 1) / count
            frame = None
            if kind == "chart" and isinstance(chart, dict):
                frame = _chart(chart, p, style=resolved_style, size=size)
            elif kind == "timeline" and events:
                frame = _timeline(events, p, shot.get("title", ""), style=resolved_style,
                                  size=size, source_line=source_line)
            elif kind in {"kpi", "counter"} and isinstance(kpi, dict):
                frame = _kpi_counter(kpi, p, style=resolved_style, size=size)
            elif kind == "comparison" and isinstance(comp, dict):
                frame = _comparison_chart(comp, p, style=resolved_style, size=size)
            elif kind == "lower_third" and isinstance(lt, dict):
                frame = _lower_third(lt, p, style=resolved_style, size=size)
            elif transformer:
                from core.transformer_motion import frame as transformer_frame
                frame = transformer_frame(shot["transformer_view"], p)
            elif kind == "diagram" and shot.get("diagram_type") == "lunar_phase":
                from core.lunar_motion import frame as lunar_frame
                frame = lunar_frame(size, text, shot["phase_range"], p, shot.get("lunar_view", "orbit"))
            elif kind in {"document", "evidence", "callout", "infographic", "diagram"} and text:
                if vertical and shot.get("bulletin_layout"):
                    from core.news_motion import portrait
                    frame = portrait(shot, p)
                if frame is None:
                    frame = _evidence(text, p, shot.get("title", ""), style=resolved_style,
                                      size=size, source_line=source_line)
            if frame is None:
                return None
            frame.save(root / f"frame_{i:04d}.png", compress_level=1)

        out = Path(build_dir) / (scene_id + ".mp4")
        cmd = [
            ffmpeg_bin(), "-y", "-loglevel", "error", "-framerate", f"{count / seconds:.9f}",
            "-i", str(root / "frame_%04d.png"), "-frames:v", str(output_frames),
            "-vf", "fps=30:round=up,format=yuv420p", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(out),
        ]
        try:
            subprocess.run(cmd, check=True, timeout=max(90, int(duration * 25)))
        except (OSError, subprocess.SubprocessError):
            return None
    if not (out.is_file() and out.stat().st_size > 1000):
        return None
    title_spec = {"chart": chart, "kpi": kpi, "counter": kpi,
                  "comparison": comp, "lower_third": lt}.get(kind, shot)
    _write_graphic_provenance(
        out, kind, shot.get("title") or shot.get("visual_prompt") or "",
        shot.get("source_refs") or [], style_id=resolved_style["theme_id"],
        rendered_title=(title_spec.get("name") or title_spec.get("title"))
        if kind == "lower_third" else title_spec.get("title"),
        rendered_copy=frame.info.get("rendered_copy", ""),
    )
    return out


def render_context_graphic(shot, duration, build_dir, scene_id, *, style=None, vertical=False):
    """Render a disclosed contextual graphic when genuine archival media is unavailable."""
    s = ensure_style(style or shot.get("style_bible"))
    size = _dims(vertical=vertical)
    w, h = size
    root = Path(build_dir) / "context_graphics"
    root.mkdir(parents=True, exist_ok=True)
    subject = str(shot.get("subject") or shot.get("title") or "Historical context")[:100]
    location = str(shot.get("location") or "Location not specified")[:120]
    period = str(shot.get("time_period") or "Date not specified")[:100]
    description = str(shot.get("visual_guardrail") or shot.get("narration") or "")[:420]
    im, d = _base(subject, "CONTEXT GRAPHIC · NOT ARCHIVAL FOOTAGE", s, size, progress=1.0)
    x0, y0, x1, y1, sc = _content_box(w, h)
    d.text((x0 + int(5 * sc), y0 + int(24 * sc)), "SCENE CONTEXT",
           font=load_body_font(max(16, int(24 * sc)), bold=True), fill=s["accent"])
    d.text((x0 + int(5 * sc), y0 + int(76 * sc)), location,
           font=load_headline_font(max(24, int(42 * sc)), location, style=s, bold=True), fill=s["ink"])
    d.text((x0 + int(5 * sc), y0 + int(142 * sc)), period,
           font=load_mono_font(max(18, int(28 * sc)), period), fill=s["muted"])
    y = y0 + int(230 * sc)
    desc_font = load_body_font(max(18, int(27 * sc)), description, bold=False)
    for line in wrap(description, width=42 if h > w else 72)[:4]:
        d.text((x0 + int(5 * sc), y), line, font=desc_font, fill=s["ink"])
        y += int(48 * sc)
    bar_top = y1 - int(84 * sc)
    d.rounded_rectangle((x0, bar_top, x1, bar_top + int(76 * sc)), radius=int(10 * sc),
                        fill=(*s["panel"], 240), outline=s["secondary"], width=2)
    notice = "ILLUSTRATIVE CONTEXT ONLY  •  NO ARCHIVAL IMAGE AVAILABLE"
    d.text((x0 + int(28 * sc), bar_top + int(24 * sc)), notice,
           font=load_body_font(max(15, int(22 * sc)), bold=True), fill=s["secondary"])
    out = root / f"{scene_id}.png"
    im.save(out, optimize=True)
    if not (out.is_file() and out.stat().st_size > 1000):
        return None
    _write_graphic_provenance(out, "context_graphic", f"{subject} · {location} · {period}",
                              style_id=s["theme_id"])
    return out


def _slate_brand():
    """Footer line of a chapter slate: the configured channel, not a fixed genre label."""
    try:
        from core import config as cfg
        name = str(getattr(cfg, "CHANNEL_NAME", "") or "").strip()
    except Exception:
        name = ""
    return name.upper()[:48] if name and name.isascii() else "DOCUMENTARY"


def render_chapter_title(title, chapter_number, duration, build_dir,
                         *, subtitle="", period="", style=None, vertical=False):
    """Create a cinematic editorial chapter opener driven by the Style Bible."""
    s = ensure_style(style, topic=str(title or ""), pipeline="shorts" if vertical else "documentary")
    size = _dims(vertical=vertical)
    w, h = size
    sc = _scale(w, h)
    root = Path(build_dir)
    root.mkdir(parents=True, exist_ok=True)
    fps = 24
    count = max(24, min(144, int(max(float(duration), 2.0) * fps)))
    safe_title = str(title or f"Chapter {chapter_number}")[:100]
    ch_num = f"{int(chapter_number):02d}"
    brand = _slate_brand()

    wm_font = load_headline_font(max(140, int(360 * sc)), ch_num, style=s, bold=True)
    k_font = load_body_font(max(18, int(26 * sc)), bold=True)
    t_font = load_headline_font(max(34, int(74 * sc)), safe_title, style=s, bold=True)
    sub_font = load_body_font(max(20, int(30 * sc)), str(subtitle), bold=False)
    per_font = load_mono_font(max(18, int(26 * sc)), str(period))
    b_font = load_body_font(max(15, int(22 * sc)), bold=True)
    margin = int(w * 0.08)

    for i in range(count):
        p = (i + 1) / count
        eased = ease_out_quint(clamp01(p * 1.45))
        im = render_background(s, size)
        d = ImageDraw.Draw(im, "RGBA")

        # Giant low-opacity architectural chapter numeral watermark (true RGBA alpha)
        wb = d.textbbox((0, 0), ch_num, font=wm_font)
        drift = int((1.0 - eased) * 40 * sc)
        _alpha_text(im, (w - margin - (wb[2] - wb[0]) + drift, int(h * 0.14)),
                    ch_num, wm_font, s["accent"][:3], 44)
        d = ImageDraw.Draw(im, "RGBA")

        # Centered-left editorial title lockup
        base_y = int(h * 0.40) + int((1.0 - eased) * 26 * sc)
        alpha = int(255 * clamp01(p * 2.4))
        d.text((margin, base_y - int(58 * sc)), f"CHAPTER {ch_num}" + (f"  ·  {period}" if period else ""),
               font=k_font, fill=(*s["accent"][:3], alpha))
        lines = _wrap_pixel(d, safe_title, t_font, w - margin * 2 - int(100 * sc), max_lines=2)
        ty = base_y
        for line in lines:
            d.text((margin, ty), line, font=t_font, fill=(*s["ink"][:3], alpha))
            ty += int(88 * sc)

        # Animated horizontal accent line expanding across lower third
        rule_y = ty + int(28 * sc)
        x_end = margin + int((w - margin * 2) * ease_in_out_cubic(clamp01(p * 1.25)))
        d.line((margin, rule_y, w - margin, rule_y), fill=(*s["grid"], 140), width=max(2, int(3 * sc)))
        d.rectangle((margin, rule_y - int(3 * sc), x_end, rule_y + int(3 * sc)), fill=s["accent"])

        if subtitle:
            d.text((margin, rule_y + int(30 * sc)), str(subtitle)[:90],
                   font=sub_font, fill=(*s["muted"][:3], alpha))
        if period and h > w:
            d.text((margin, rule_y + int(80 * sc)), str(period)[:32],
                   font=per_font, fill=(*s["secondary"][:3], alpha))
        d.text((margin, h - int(h * 0.08)), brand, font=b_font, fill=(*s["muted"][:3], 200))
        im.save(root / f"title_{int(chapter_number):02d}_{i:04d}.png", compress_level=1)

    out = root / f"chapter_title_{int(chapter_number):02d}.mp4"
    cmd = [
        ffmpeg_bin(), "-y", "-loglevel", "error", "-framerate", str(fps),
        "-i", str(root / f"title_{int(chapter_number):02d}_%04d.png"),
        "-t", f"{float(duration):.3f}", "-vf", "fps=30,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(out),
    ]
    try:
        subprocess.run(cmd, check=True, timeout=max(60, int(duration * 20)))
    except (OSError, subprocess.SubprocessError):
        return None
    if not (out.is_file() and out.stat().st_size > 1000):
        return None
    _write_graphic_provenance(out, "chapter_title", safe_title, style_id=s["theme_id"])
    return out
