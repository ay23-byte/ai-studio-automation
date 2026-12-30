"""Animated location & trade-route maps drawn from bundled Natural Earth data.

A map beat is drawn, never photographed or generated: the coastline comes from
``assets/maps/land-50m.json`` and pins prefer the bundled
gazetteers (``places-50m.json``, topped up by ``places-supplement-10m.json`` for
places the 50m list omits, such as Chernobyl). Coordinates a script happens to
carry are ignored — the pin is only ever placed from bundled data or a staged OpenStreetMap node. There are deliberately no political borders: a coastline makes no border
claim, and this repository's visual rules allow none without support.

Visual upgrades integrated with ``core.visual_style_bible``:
- Topic-matched color themes (dark cinematic crimson, vintage archival paper,
  blueprint cyan, economic gold, editorial newsroom, space observatory).
- Curved quadratic trade/migration routes with dashed preview trail & glowing
  animated lead marker.
- Concentric expanding pulse rings around active regions.
- Degree-labelled lat/lon graticule + subtle compass rose + era badge.
- Supports both 16:9 (1920x1080) and 9:16 (1080x1920) vertical framing.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import unicodedata
from functools import lru_cache
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin
from core.visual_style_bible import (
    clamp01,
    ease_in_out_cubic,
    ease_out_cubic,
    ensure_style,
    load_body_font,
    load_headline_font,
    load_mono_font,
    render_background,
)

MAP_DIR = Path(__file__).resolve().parent.parent / "assets" / "maps"
W, H = 1920, 1080
# Legacy constants kept for backward compatibility.
BG = (14, 15, 20)
LAND = (48, 52, 62)
LAND_EDGE = (118, 112, 106)
WHITE = (242, 238, 230)
MUTED = (162, 166, 178)
RED = (204, 48, 46)
YELLOW = (212, 172, 106)
PIN = (204, 48, 46)

# Requests whose modern spelling the older gazetteer rows do not carry.
ALIASES = {
    "kyiv": "kiev", "kiev": "kiev", "new york city": "new york",
    "saint petersburg": "st petersburg", "st petersburg": "st petersburg",
    "bombay": "mumbai", "calcutta": "kolkata", "peking": "beijing",
    "usa": "united states of america", "united states": "united states of america",
    "uk": "united kingdom", "britain": "united kingdom",
}


def _norm(text) -> str:
    value = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


@lru_cache(maxsize=1)
def _gazetteer() -> tuple[tuple, ...]:
    rows = []
    for name in ("places-50m.json", "places-supplement-10m.json"):
        path = MAP_DIR / name
        if not path.is_file():
            continue
        for row in json.loads(path.read_text(encoding="utf-8")).get("places") or []:
            rows.append((str(row[0]), str(row[1]), float(row[2]), float(row[3]), int(row[4] or 0)))
    return tuple(rows)


@lru_cache(maxsize=1)
def _index() -> dict:
    by_name: dict[str, list] = {}
    for row in _gazetteer():
        by_name.setdefault(_norm(row[0]), []).append(row)
    for rows in by_name.values():
        rows.sort(key=lambda r: -r[4])
    return by_name


def resolve_place(name) -> dict | None:
    """The bundled record for a place name, or ``None`` when neither gazetteer has it."""
    wanted = _norm(name)
    if not wanted:
        return None
    by_name = _index()
    for key in (wanted, ALIASES.get(wanted, "")):
        if key in by_name:
            row = by_name[key][0]
            return {"name": row[0], "country": row[1], "lat": row[2], "lon": row[3], "population": row[4]}
    staged = os.environ.get("STUDIO_OSM_NODE")
    if staged:
        from core.source_assets import osm_place
        path = Path(staged)
        if path.stat().st_size > 500000:
            raise ValueError("Oversized OSM file")
        place = osm_place(json.loads(path.read_text(encoding="utf8")))
        if _norm(place["name"]) == wanted:
            return place
    tokens = set(wanted.split())
    matches = [rows[0] for key, rows in by_name.items()
               if set(key.split()) == tokens or key in wanted or wanted in key]
    if not matches:
        return None
    row = max(matches, key=lambda r: r[4])
    return {"name": row[0], "country": row[1], "lat": row[2], "lon": row[3], "population": row[4]}


def _place_entries(shot) -> tuple[list[dict], list[str]]:
    """Requested places for one shot: explicit map_spec first, then its location."""
    spec = shot.get("map_spec") if isinstance(shot.get("map_spec"), dict) else {}
    entries = []
    raw = spec.get("places") or shot.get("map_places") or []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            entries.append({"name": str(item.get("name") or item.get("place") or ""),
                            "label": str(item.get("label") or "")})
        elif str(item).strip():
            entries.append({"name": str(item).strip(), "label": ""})
    route = [str(item) for item in (spec.get("route") or []) if str(item).strip()] \
        if isinstance(spec.get("route"), list) else []
    if not entries and not route:
        for key in ("location", "subject"):
            value = str(shot.get(key) or "").strip()
            if value:
                entries.append({"name": value, "label": ""})
                break
    return [{"request": entry["name"], "label": entry["label"]} for entry in entries], route


def places_for_shot(shot) -> tuple[list[dict], list[str]]:
    """``(plotted, missing)``: bundled records with labels, and names with no record."""
    entries, _route = _place_entries(shot)
    plotted, missing, seen = [], [], set()
    for entry in entries:
        record = resolve_place(entry["request"]) or resolve_place(entry["request"].split(",")[0])
        if record is None:
            if entry["request"] not in missing:
                missing.append(entry["request"])
            continue
        key = (record["name"], record["lat"], record["lon"])
        if key in seen:
            continue
        seen.add(key)
        plotted.append({**record, "label": entry["label"] or entry["request"].split(",")[0].strip() or record["name"]})
    return plotted, missing


@lru_cache(maxsize=1)
def _land() -> tuple[list, list]:
    path = MAP_DIR / "land-50m.json"
    if not path.is_file():
        return [], []
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("land") or [], data.get("holes") or []


def _bounds(plotted):
    lons = sorted(p["lon"] for p in plotted)
    span = lons[-1] - lons[0]
    if span > 180:
        lons = [lon + 360 if lon < 0 else lon for lon in lons]
        lons.sort()
        span = lons[-1] - lons[0]
    lats = [p["lat"] for p in plotted]
    pad_lon = max(span * 0.24, 3.5 if len(plotted) == 1 else 1.8)
    pad_lat = max((max(lats) - min(lats)) * 0.28, 2.5 if len(plotted) == 1 else 1.5)
    lon_lo, lon_hi = min(lons) - pad_lon, max(lons) + pad_lon
    lat_lo, lat_hi = min(lats) - pad_lat, max(lats) + pad_lat
    if lon_hi - lon_lo < 20:
        mid = (lon_lo + lon_hi) / 2
        lon_lo, lon_hi = mid - 10, mid + 10
    if lat_hi - lat_lo < 13:
        mid = (lat_lo + lat_hi) / 2
        lat_lo, lat_hi = mid - 6.5, mid + 6.5
    return lon_lo, lon_hi, max(lat_lo, -84), min(lat_hi, 84)


def _projector(bounds, panel, zoom=1.0):
    lon0, lon1, lat0, lat1 = bounds
    mid_lat = math.radians((lat0 + lat1) / 2)
    span_lon = max((lon1 - lon0) * math.cos(mid_lat), 1e-6)
    span_lat = max(lat1 - lat0, 1e-6)
    cx, cy = (lon0 + lon1) / 2, (lat0 + lat1) / 2
    left, top, right, bottom = panel
    pcx, pcy = (left + right) / 2, (top + bottom) / 2
    scale = min((right - left) / span_lon, (bottom - top) / span_lat) / zoom

    def project(lon, lat, scale_lon=math.cos(mid_lat)):
        return pcx + (lon - cx) * scale_lon * scale, pcy - (lat - cy) * scale

    return project


def _curved_arc(start, end, steps=48):
    """Smooth quadratic arc lifting perpendicular to the chord for route clarity."""
    x0, y0 = start
    x1, y1 = end
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    lift = min(130.0, dist * 0.22)
    nx, ny = (-dy / dist, dx / dist) if dist > 1 else (0.0, -1.0)
    # Curve gently upward on screen whenever possible
    if ny > 0:
        nx, ny = -nx, -ny
    cx = (x0 + x1) / 2 + nx * lift
    cy = (y0 + y1) / 2 + ny * lift
    pts = []
    for i in range(steps + 1):
        t = i / steps
        inv = 1.0 - t
        pts.append((inv * inv * x0 + 2 * inv * t * cx + t * t * x1,
                    inv * inv * y0 + 2 * inv * t * cy + t * t * y1))
    return pts


def _fmt_deg(val, pos, neg):
    while val > 180:
        val -= 360
    while val < -180:
        val += 360
    hemi = pos if val >= 0 else neg
    return f"{abs(int(round(val)))}°{hemi}"


def _draw_compass(draw, cx, cy, r, style):
    ink = style["ink"]
    accent = style["accent"]
    muted = style["muted"]
    draw.ellipse((cx - r, cy - r, cx + r, cy + r),
                 fill=(*style["panel"][:3], 185), outline=(*style["grid"][:3], 220), width=2)
    draw.polygon([(cx, cy - r + 5), (cx - 6, cy), (cx + 6, cy)], fill=accent)
    draw.polygon([(cx, cy + r - 5), (cx - 6, cy), (cx + 6, cy)], fill=muted)
    nf = load_body_font(max(12, int(r * 0.42)), "N", bold=True)
    nb = draw.textbbox((0, 0), "N", font=nf)
    draw.text((cx - (nb[2] - nb[0]) // 2, cy - r - int(r * 0.58)), "N", font=nf, fill=ink)


def _frame(plotted, route_names, title, period, missing, progress, zoom,
           style=None, size=None):
    from PIL import Image, ImageDraw

    s = ensure_style(style, topic=str(title or ""))
    w, h = (int(size[0]), int(size[1])) if size else (W, H)
    sc = min(w, h) / 1080.0
    margin = int(w * (0.068 if h > w else 0.058))
    panel = (margin, int(h * (0.21 if h > w else 0.235)),
             w - margin, h - int(h * (0.14 if h > w else 0.135)))

    bounds = _bounds(plotted)
    project = _projector(bounds, panel, zoom)
    lon0, lon1, lat0, lat1 = bounds
    shift = 360.0 if lon0 > 180 else 0.0

    image = render_background(s, (w, h))
    draw = ImageDraw.Draw(image, "RGBA")
    draw.rectangle(panel, fill=s["ocean"])

    # Land polygons on dedicated masked RGBA layer so coastlines never spill
    # outside the panel AND ocean background stays 100% intact.
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    land, _holes = _land()
    land_fill = (*s["land"][:3], 255)
    land_edge = (*s["land_edge"][:3], 255)
    min_lon_box, max_lon_box = lon0 - 25.0, lon1 + 25.0
    min_lat_box, max_lat_box = lat0 - 20.0, lat1 + 20.0
    for polygon in land:
        if len(polygon) < 3:
            continue
        # Test bounding box only — NEVER drop individual vertices from a kept
        # polygon or coastlines get joined by false diagonal chords across land!
        shifted = [(lon + shift if lon < lon0 - 180 else lon, lat) for lon, lat in polygon]
        plons = [pt[0] for pt in shifted]
        plats = [pt[1] for pt in shifted]
        if max(plons) < min_lon_box or min(plons) > max_lon_box:
            continue
        if max(plats) < min_lat_box or min(plats) > max_lat_box:
            continue
        points = [project(lon2, lat) for lon2, lat in shifted]
        odraw.polygon(points, fill=land_fill, outline=land_edge)
    from PIL import ImageChops
    clip = Image.new("L", (w, h), 0)
    ImageDraw.Draw(clip).rectangle(panel, fill=255)
    alpha = ImageChops.multiply(overlay.split()[3], clip)
    overlay.putalpha(alpha)
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

    # Graticule grid + degree labels
    draw = ImageDraw.Draw(image, "RGBA")
    grid_step = 5 if (lon1 - lon0) < 40 else (10 if (lon1 - lon0) < 95 else 20)
    deg_font = load_mono_font(max(12, int(15 * sc)))
    grid_col = (*s["grid"][:3], 125)
    for lon in range(int(lon0 // grid_step * grid_step), int(lon1) + grid_step, grid_step):
        x1, _ = project(lon, max(lat0, -84))
        if panel[0] + 18 <= x1 <= panel[2] - 18:
            draw.line((x1, panel[1], x1, panel[3]), fill=grid_col, width=1)
            draw.text((x1 + 5, panel[1] + 6), _fmt_deg(lon, "E", "W"), font=deg_font, fill=(*s["muted"][:3], 185))
    for lat in range(int(lat0 // grid_step * grid_step), int(lat1) + grid_step, grid_step):
        _, y1 = project(lon0, lat)
        if panel[1] + 18 <= y1 <= panel[3] - 18:
            draw.line((panel[0], y1, panel[2], y1), fill=grid_col, width=1)
            draw.text((panel[0] + 8, y1 + 4), _fmt_deg(lat, "N", "S"), font=deg_font, fill=(*s["muted"][:3], 185))

    draw.rectangle(panel, outline=s["land_edge"], width=2)

    # Editorial header (drawn on top so coastlines never clip it)
    top_y = int(h * (0.068 if h > w else 0.062))
    k_font = load_body_font(max(16, int(23 * sc)), "LOCATION MAP", bold=True)
    draw.rectangle((margin, top_y + int(10 * sc), margin + int(32 * sc), top_y + int(14 * sc)), fill=s["accent"])
    draw.text((margin + int(44 * sc), top_y), "GEOGRAPHICAL MAP", font=k_font, fill=s["accent"])

    # Prominent historical era / period stamp in top-right; auto-fit font and
    # word-boundary ellipsize (never slice mid-word), then reserve its width so
    # long titles never collide with the badge.
    reserve_w = 0
    if period:
        p_txt = " ".join(str(period).split())
        max_badge_w = int((w - margin * 2) * (0.42 if h > w else 0.36))
        p_size = max(20, int((34 if h > w else 38) * sc))
        p_min = max(16, int(20 * sc))
        pf = load_headline_font(p_size, p_txt, style=s, bold=True)
        while p_size > p_min and draw.textbbox((0, 0), p_txt, font=pf)[2] > max_badge_w:
            p_size -= 2
            pf = load_headline_font(p_size, p_txt, style=s, bold=True)
        if draw.textbbox((0, 0), p_txt, font=pf)[2] > max_badge_w:
            words = p_txt.split()
            while len(words) > 1 and draw.textbbox((0, 0), " ".join(words) + "…", font=pf)[2] > max_badge_w:
                words.pop()
            p_txt = " ".join(words) + "…"
        pb = draw.textbbox((0, 0), p_txt, font=pf)
        pw = pb[2] - pb[0]
        reserve_w = pw + int(48 * sc)
        px = w - margin - pw
        py = top_y + int(38 * sc)
        draw.text((px, py), p_txt, font=pf, fill=s["secondary"])

    t_str = str(title)[:90]
    avail_w = w - margin * 2 - reserve_w
    t_size = int((44 if h > w else 50) * sc)
    t_font = load_headline_font(max(24, t_size), t_str, style=s, bold=True)
    while t_size > int(26 * sc) and draw.textbbox((0, 0), t_str, font=t_font)[2] > avail_w:
        t_size -= 2
        t_font = load_headline_font(t_size, t_str, style=s, bold=True)
    draw.text((margin, top_y + int(42 * sc)), t_str, font=t_font, fill=s["ink"])

    # Map pin screen positions
    points = {}
    for place in plotted:
        lon = place["lon"] + shift if place["lon"] < lon0 - 180 else place["lon"]
        spot = project(lon, place["lat"])
        points[_norm(place["label"])] = spot
        points.setdefault(_norm(place["name"]), spot)

    # Curved trade/migration routes drawn beneath pins
    if route_names and len(route_names) >= 2:
        route_points = []
        for name in route_names:
            spot = points.get(_norm(name)) or points.get(_norm(str(name).split(",")[0]))
            if not spot:
                record = resolve_place(name)
                spot = points.get(_norm(record["name"])) if record else None
            if spot:
                route_points.append(spot)
        segs = list(zip(route_points, route_points[1:]))
        for seg_idx, (start, end) in enumerate(segs):
            arc = _curved_arc(start, end, steps=48)
            # Subtle dashed full trajectory preview
            for k in range(0, len(arc) - 2, 3):
                draw.line([arc[k], arc[k + 1]], fill=(*s["secondary"][:3], 90), width=max(2, int(2 * sc)))
            frac = clamp01((progress * 1.45 - 0.35) * len(segs) - seg_idx)
            if frac <= 0:
                continue
            upto = max(2, int(len(arc) * frac))
            active_arc = arc[:upto]
            draw.line(active_arc, fill=s["secondary"], width=max(3, int(5 * sc)), joint="curve")
            hx, hy = active_arc[-1]
            r_head = max(5, int(7 * sc))
            draw.ellipse((hx - r_head - 5, hy - r_head - 5, hx + r_head + 5, hy + r_head + 5),
                         outline=(*s["secondary"][:3], 170), width=2)
            draw.ellipse((hx - r_head, hy - r_head, hx + r_head, hy + r_head),
                         fill=s["ink"], outline=s["secondary"], width=2)

    # Animated city/region focus rings & labels
    lbl_font_cache = {}
    for index, place in enumerate(plotted):
        start_at = 0.12 + 0.50 * (index / max(len(plotted), 1))
        if progress < start_at:
            continue
        age = ease_out_cubic(clamp01((progress - start_at) / 0.18))
        x, y = points[_norm(place["label"])]
        # Double concentric focus ring
        outer = int((18 + 30 * age) * sc)
        inner = int((11 + 14 * age) * sc)
        draw.ellipse((x - outer, y - outer, x + outer, y + outer),
                     outline=(*s["accent"][:3], int(150 * (1.0 - 0.35 * age))), width=max(2, int(2 * sc)))
        draw.ellipse((x - inner, y - inner, x + inner, y + inner),
                     outline=s["accent"], width=max(2, int(3 * sc)))
        draw.ellipse((x - 9 * sc, y - 9 * sc, x + 9 * sc, y + 9 * sc),
                     fill=s["accent"], outline=s["ink"], width=2)
        draw.line((x, y, x, y - 28 * age * sc), fill=s["accent"], width=max(2, int(3 * sc)))

        label = place["label"][:36]
        if label not in lbl_font_cache:
            lbl_font_cache[label] = load_body_font(max(18, int(27 * sc)), label, bold=True)
        font = lbl_font_cache[label]
        box = draw.textbbox((0, 0), label, font=font)
        wl, hl = box[2] - box[0], box[3] - box[1]
        lx = x + int(20 * sc) if index % 2 == 0 else x - wl - int(20 * sc)
        lx = min(max(lx, panel[0] + int(16 * sc)), panel[2] - int(18 * sc) - wl)
        ly = max(y - int(58 * sc), panel[1] + int(22 * sc))
        draw.rounded_rectangle((lx - 12, ly - 7, lx + wl + 14, ly + hl + 12),
                               radius=int(7 * sc), fill=(*s["panel"][:3], 238),
                               outline=s["accent"] if index == 0 else s["grid"], width=2)
        draw.text((lx, ly), label, font=font, fill=s["ink"])

    # Subtle compass rose in panel bottom-right
    _draw_compass(draw, panel[2] - int(52 * sc), panel[3] - int(52 * sc), int(26 * sc), s)

    # Honest Natural Earth attribution & unplotted notice
    footer = "Coastlines: Natural Earth (public domain) · no political borders shown"
    if any(p.get("osm_id") for p in plotted):
        footer = "Natural Earth · © OpenStreetMap contributors · openstreetmap.org/copyright"
    if period:
        footer += f" · geography as today; events: {period}"[:110]
    if missing:
        footer += " · not plotted (not in bundled gazetteer): " + ", ".join(missing[:3])[:70]
    ff = load_body_font(max(13, int(20 * sc)), footer, bold=False)
    draw.text((margin, h - int(h * 0.088)), footer, font=ff, fill=s["muted"])
    return image


def render_map_scene(shot, duration, build_dir, scene_id, *, style=None, vertical=False):
    """Render one animated map clip, or ``None`` when no named place can be plotted."""
    if str(shot.get("visual_type") or "").strip().lower() != "map":
        return None
    plotted, missing = places_for_shot(shot)
    if not plotted:
        return None
    _entries, route_names = _place_entries(shot)
    spec = shot.get("map_spec") if isinstance(shot.get("map_spec"), dict) else {}
    title = str(spec.get("title") or shot.get("on_screen_text") or shot.get("title") or "Where it happened")
    period = str(spec.get("period") or spec.get("date") or shot.get("time_period") or "")
    resolved_style = ensure_style(style or shot.get("style_bible"), topic=title,
                                  pipeline="shorts" if vertical else "documentary")
    size = (1080, 1920) if vertical else (W, H)

    root = Path(build_dir) / "map_frames" / scene_id
    root.mkdir(parents=True, exist_ok=True)
    fps = 24
    count = max(24, min(240, int(max(float(duration), 2.0) * fps)))
    for index in range(count):
        progress = (index + 1) / count
        eased = ease_in_out_cubic(progress)
        frame = _frame(plotted, route_names, title, period, missing, eased,
                       zoom=1.18 - 0.18 * eased, style=resolved_style, size=size)
        frame.save(root / f"frame_{index:04d}.png", compress_level=1)
    out = Path(build_dir) / (scene_id + ".mp4")
    from core.ffmpeg_utils import video_encoder_args
    command = [
        ffmpeg_bin(), "-y", "-loglevel", "error", "-framerate", str(count / float(duration)),
        "-i", str(root / "frame_%04d.png"), "-t", f"{float(duration):.3f}",
        "-vf", "fps=30,format=yuv420p",
        *video_encoder_args(["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"], quality=20, fps=30),
        "-movflags", "+faststart", str(out),
    ]
    try:
        subprocess.run(command, check=True, timeout=max(90, int(duration * 25)))
    except (OSError, subprocess.SubprocessError):
        return None
    if not out.is_file() or out.stat().st_size <= 1000:
        return None
    return out
