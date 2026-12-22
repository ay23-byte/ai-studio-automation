"""Animated location maps drawn from the bundled Natural Earth data.

A map beat is drawn, never photographed or generated: the coastline comes from
``assets/maps/land-50m.json`` and every pin uses coordinates from the bundled
gazetteers (``places-50m.json``, topped up by ``places-supplement-10m.json`` for
places the 50m list omits, such as Chernobyl). Coordinates a script happens to
carry are ignored — the pin is only ever placed where the bundled data puts the
place. There are deliberately no political borders: a coastline makes no border
claim, and this repository's visual rules allow none without support.

Animation order (the framework's "what animates, in what order"): the land and
title are established first, the view eases in, each pin drops in turn with its
label, and a route — only when the storyboard asks for one — is drawn between
the pins in the order given. A place that is in neither gazetteer is named in
the footer as not plotted, rather than being placed from a guessed coordinate.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import unicodedata
from functools import lru_cache
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin
from core.fonts import load_font

MAP_DIR = Path(__file__).resolve().parent.parent / "assets" / "maps"
W, H = 1920, 1080
BG = (10, 15, 24)
LAND = (38, 52, 66)
LAND_EDGE = (88, 110, 128)
WHITE = (238, 236, 229)
MUTED = (157, 168, 180)
RED = (171, 133, 74)
YELLOW = (218, 184, 115)
PIN = (232, 84, 72)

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
def _gazetteer() -> tuple[dict, ...]:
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
        rows.sort(key=lambda r: -r[4])            # the London with 8.5m people, not the township
    return by_name


def resolve_place(name) -> dict | None:
    """The bundled record for a place name, or ``None`` when neither gazetteer has it."""
    wanted = _norm(name)
    if not wanted:
        return None
    by_name = _index()
    candidates = [wanted, ALIASES.get(wanted, "")]
    for key in candidates:
        if key in by_name:
            row = by_name[key][0]
            return {"name": row[0], "country": row[1], "lat": row[2], "lon": row[3], "population": row[4]}
    # A token-exact or substring match ("Pripyat, Ukraine" handled by the caller;
    # "New York" inside "New York City" here), preferring the largest place.
    tokens = set(wanted.split())
    matches = [rows[0] for key, rows in by_name.items()
               if set(key.split()) == tokens or key in wanted or wanted in key]
    if not matches:
        return None
    row = max(matches, key=lambda r: r[4])
    return {"name": row[0], "country": row[1], "lat": row[2], "lon": row[3], "population": row[4]}


def _place_entries(shot) -> list[dict]:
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
        # "Pripyat, Ukraine" resolves by its first part; the country is context.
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
    # Unwrap across the antimeridian when the short way crosses it.
    span = lons[-1] - lons[0]
    if span > 180:
        lons = [lon + 360 if lon < 0 else lon for lon in lons]
        lons.sort()
        span = lons[-1] - lons[0]
    lats = [p["lat"] for p in plotted]
    pad_lon = max(span * 0.22, 3.5 if len(plotted) == 1 else 1.5)
    pad_lat = max((max(lats) - min(lats)) * 0.25, 2.5 if len(plotted) == 1 else 1.2)
    lon_lo, lon_hi = min(lons) - pad_lon, max(lons) + pad_lon
    lat_lo, lat_hi = min(lats) - pad_lat, max(lats) + pad_lat
    # Places a few kilometres apart still need a landscape around them.
    if lon_hi - lon_lo < 20:
        mid = (lon_lo + lon_hi) / 2
        lon_lo, lon_hi = mid - 10, mid + 10
    if lat_hi - lat_lo < 13:
        mid = (lat_lo + lat_hi) / 2
        lat_lo, lat_hi = mid - 6.5, mid + 6.5
    return lon_lo, lon_hi, max(lat_lo, -84), min(lat_hi, 84)


def _projector(bounds, zoom=1.0):
    lon0, lon1, lat0, lat1 = bounds
    mid_lat = math.radians((lat0 + lat1) / 2)
    span_lon = max((lon1 - lon0) * math.cos(mid_lat), 1e-6)
    span_lat = max(lat1 - lat0, 1e-6)
    cx, cy = (lon0 + lon1) / 2, (lat0 + lat1) / 2
    left, top, right, bottom = 110, 250, W - 110, H - 180
    scale = min((right - left) / span_lon, (bottom - top) / span_lat) / zoom

    def project(lon, lat, scale_lon=math.cos(mid_lat)):
        x = W / 2 + (lon - cx) * scale_lon * scale
        y = H / 2 + 35 - (lat - cy) * scale
        return x, y

    return project


def _frame(plotted, route_names, title, period, missing, progress, zoom):
    from PIL import Image, ImageDraw

    bounds = _bounds(plotted)
    project = _projector(bounds, zoom)
    lon0, lon1, lat0, lat1 = bounds
    shift = 360.0 if lon0 > 180 else 0.0
    panel = (110, 250, W - 110, H - 180)

    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)
    draw.rectangle(panel, fill=(13, 24, 38))            # ocean

    # Land on its own layer, clipped to the panel, so a coastline can never
    # paint over the header or spill outside the map.
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    land, holes = _land()
    for polygon in land:
        points = []
        for lon, lat in polygon:
            lon2 = lon + shift if lon < lon0 - 180 else lon
            if lon0 - 25 <= lon2 <= lon1 + 25 and lat0 - 20 <= lat <= lat1 + 20:
                points.append(project(lon2, lat))
        if len(points) >= 3:
            odraw.polygon(points, fill=LAND + (255,), outline=LAND_EDGE + (255,))
    # Lakes are already holes in the land polygons; nothing to draw for them.
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rectangle(panel, fill=255)
    image.paste(overlay, (0, 0), mask)
    draw = ImageDraw.Draw(image)
    draw.rectangle(panel, outline=(54, 65, 79), width=2)
    for lon in range(int(lon0 // 5 * 5), int(lon1) + 1, 5):
        x1, _y1 = project(lon, max(lat0, -84))
        if panel[0] <= x1 <= panel[2]:
            draw.line((x1, panel[1], x1, panel[3]), fill=(28, 42, 58), width=1)
    for lat in range(int(lat0 // 5 * 5), int(lat1) + 1, 5):
        _x1, y1 = project(lon0, lat)
        if panel[1] <= y1 <= panel[3]:
            draw.line((panel[0], y1, panel[2], y1), fill=(28, 42, 58), width=1)

    # The header is drawn after the land so no coastline can cover it.
    draw.rectangle((0, 0, W, 12), fill=RED)
    draw.text((110, 72), "LOCATION MAP", font=load_font(25, True), fill=YELLOW)
    draw.text((110, 125), str(title)[:90], font=load_font(54, True, title), fill=WHITE)
    draw.line((110, 220, W - 110, 220), fill=(54, 65, 79), width=2)

    points = {}
    for place in plotted:
        lon = place["lon"] + shift if place["lon"] < lon0 - 180 else place["lon"]
        spot = project(lon, place["lat"])
        points[_norm(place["label"])] = spot
        points.setdefault(_norm(place["name"]), spot)

    # Route first, so the pins sit on top of it.
    if route_names and len(route_names) >= 2:
        route_points = []
        for name in route_names:
            spot = points.get(_norm(name)) or points.get(_norm(str(name).split(",")[0]))
            if not spot:
                record = resolve_place(name)
                spot = points.get(_norm(record["name"])) if record else None
            if spot:
                route_points.append(spot)
        for segment, (start, end) in enumerate(zip(route_points, route_points[1:])):
            frac = min(1.0, max(0.0, progress * 2 - 1 - segment))
            if frac <= 0:
                continue
            mid = (start[0] + (end[0] - start[0]) * frac, start[1] + (end[1] - start[1]) * frac)
            draw.line([start, mid], fill=YELLOW, width=4)

    for index, place in enumerate(plotted):
        start_at = 0.15 + 0.55 * (index / max(len(plotted), 1))
        if progress < start_at:
            continue
        age = min(1.0, (progress - start_at) / 0.12)
        x, y = points[_norm(place["label"])]
        pulse = 14 + 26 * age
        draw.ellipse((x - pulse, y - pulse, x + pulse, y + pulse), outline=PIN, width=3)
        draw.ellipse((x - 9, y - 9, x + 9, y + 9), fill=PIN, outline=WHITE, width=2)
        draw.line((x, y, x, y - 26 * age), fill=PIN, width=3)
        label = place["label"][:36]
        font = load_font(30, True, label)
        box = draw.textbbox((0, 0), label, font=font)
        width_label = box[2] - box[0]
        lx = x + 18 if index % 2 == 0 else x - width_label - 18
        lx = min(max(lx, 120), W - 130 - width_label)
        ly = max(y - 52, 248)
        draw.rounded_rectangle((lx - 10, ly - 6, lx + (box[2] - box[0]) + 12, ly + (box[3] - box[1]) + 12),
                               radius=8, fill=(21, 29, 40), outline=(54, 65, 79), width=2)
        draw.text((lx, ly), label, font=font, fill=WHITE)

    footer = "Coastlines: Natural Earth (public domain) · no political borders shown"
    if period:
        footer += f" · geography as today; events: {period}"[:140]
    if missing:
        footer += " · not plotted (not in the bundled gazetteer): " + ", ".join(missing[:3])[:90]
    draw.text((110, H - 110), footer, font=load_font(22, False, footer), fill=MUTED)
    return image


def render_map_scene(shot, duration, build_dir, scene_id):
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
    root = Path(build_dir) / "map_frames" / scene_id
    root.mkdir(parents=True, exist_ok=True)
    fps = 15
    count = max(30, min(180, int(max(float(duration), 2) * fps)))
    for index in range(count):
        progress = (index + 1) / count
        eased = progress * progress * (3 - 2 * progress)
        frame = _frame(plotted, route_names, title, period, missing, eased, zoom=1.14 - 0.14 * eased)
        frame.save(root / f"frame_{index:04d}.png", optimize=True)
    out = Path(build_dir) / (scene_id + ".mp4")
    command = [ffmpeg_bin(), "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(root / "frame_%04d.png"),
               "-t", f"{float(duration):.3f}", "-vf", "fps=30,format=yuv420p", "-c:v", "libx264",
               "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(out)]
    try:
        subprocess.run(command, check=True, timeout=max(90, int(duration * 20)))
    except (OSError, subprocess.SubprocessError):
        return None
    if not out.is_file() or out.stat().st_size <= 1000:
        return None
    return out
