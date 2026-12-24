"""Dynamic Visual Style Bible for consistent documentary, news and Shorts design.

Every project resolves ONE immutable Style Bible from its topic, category,
pipeline format, and optional creator brand overrides. All local motion
graphics, animated maps, chapter title slates, evidence cards, and lower
thirds read from that same Style Bible so visual identity stays coherent
across every scene and chapter instead of drifting randomly.

No external images, fonts, or network calls are required: backgrounds use
deterministic procedural gradients, subtle vignettes, architectural grids,
and aged-paper grain, while typography honors script-aware Devanagari
fallback through ``core.fonts``.
"""
from __future__ import annotations

import functools
import math
import random
import re
from pathlib import Path
from typing import Any

from core.fonts import contains_devanagari, load_font as _core_load_font

_SERIF_BOLD = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf",
    "C:/Windows/Fonts/georgiab.ttf",
    "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
)
_SERIF_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
    "C:/Windows/Fonts/georgia.ttf",
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
)
_MONO_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
    "C:/Windows/Fonts/consola.ttf",
)

# Palette fields use RGB tuples; hex equivalents are exported in to_dict() for
# Remotion/SVG/CSS consumers so Python and web renderers share exact tokens.
THEMES: dict[str, dict[str, Any]] = {
    "dark_cinematic_editorial": {
        "label": "Dark Cinematic Editorial",
        "description": (
            "Deep obsidian-charcoal editorial canvas with crimson accents, warm "
            "alabaster typography, muted brass highlights, and serif headlines."
        ),
        "headline_family": "serif",
        "background_mode": "editorial_grid",
        "bg": (14, 15, 20),
        "bg_alt": (26, 23, 30),
        "panel": (24, 26, 34),
        "panel_alt": (33, 31, 40),
        "ink": (242, 238, 230),
        "muted": (162, 166, 178),
        "accent": (204, 48, 46),
        "secondary": (212, 172, 106),
        "positive": (78, 184, 134),
        "negative": (218, 72, 68),
        "grid": (52, 54, 66),
        "ocean": (18, 24, 34),
        "land": (48, 52, 62),
        "land_edge": (118, 112, 106),
        "highlight_wash": (204, 48, 46, 56),
        "camera_language": "deliberate push-in, measured lateral drift, held wide reveals",
        "transition_language": "motivated hard cuts and restrained cross-dissolves",
        "easing_curve": "cubic-bezier(0.22, 1, 0.36, 1)",
        "grain_strength": 6,
        "vignette_strength": 0.42,
        "border_style": "top_accent_bar",
    },
    "vintage_archival_paper": {
        "label": "Vintage Archival Paper",
        "description": (
            "Warm aged parchment paper aesthetic with sepia ink, vermilion "
            "editorial accents, antique borders, fine grain, and serif display type."
        ),
        "headline_family": "serif",
        "background_mode": "archival_paper",
        "bg": (236, 224, 198),
        "bg_alt": (216, 199, 166),
        "panel": (244, 235, 214),
        "panel_alt": (224, 209, 179),
        "ink": (34, 28, 22),
        "muted": (106, 92, 74),
        "accent": (168, 46, 36),
        "secondary": (118, 86, 42),
        "positive": (54, 112, 78),
        "negative": (164, 46, 38),
        "grid": (182, 166, 136),
        "ocean": (196, 204, 198),
        "land": (226, 208, 172),
        "land_edge": (122, 98, 68),
        "highlight_wash": (218, 168, 68, 72),
        "camera_language": "slow archival pan, gentle Ken Burns drift, page push-ins",
        "transition_language": "warm page dissolves and ink-line wipes",
        "easing_curve": "cubic-bezier(0.33, 1, 0.68, 1)",
        "grain_strength": 11,
        "vignette_strength": 0.30,
        "border_style": "double_hairline",
    },
    "science_blueprint": {
        "label": "Science & Engineering Blueprint",
        "description": (
            "Deep slate-navy technical canvas with electric cyan vectors, "
            "crisp coordinate grids, geometric sans headlines, and precision ticks."
        ),
        "headline_family": "sans",
        "background_mode": "blueprint_grid",
        "bg": (10, 20, 34),
        "bg_alt": (16, 34, 56),
        "panel": (18, 34, 54),
        "panel_alt": (24, 44, 68),
        "ink": (238, 244, 252),
        "muted": (146, 172, 198),
        "accent": (56, 206, 232),
        "secondary": (246, 192, 86),
        "positive": (72, 212, 152),
        "negative": (242, 92, 92),
        "grid": (34, 64, 96),
        "ocean": (10, 22, 38),
        "land": (34, 62, 88),
        "land_edge": (82, 172, 206),
        "highlight_wash": (56, 206, 232, 54),
        "camera_language": "controlled orthographic zooms, clean axis tracks",
        "transition_language": "precision wipes and crisp frame-aligned cuts",
        "easing_curve": "cubic-bezier(0.16, 1, 0.3, 1)",
        "grain_strength": 3,
        "vignette_strength": 0.32,
        "border_style": "corner_brackets",
    },
    "economic_ledger": {
        "label": "Economic & Financial Editorial",
        "description": (
            "Midnight emerald-slate editorial palette with restrained bullion "
            "gold, emerald growth markers, tabular axes, and serif headlines."
        ),
        "headline_family": "serif",
        "background_mode": "editorial_grid",
        "bg": (12, 22, 22),
        "bg_alt": (18, 36, 34),
        "panel": (20, 34, 34),
        "panel_alt": (28, 46, 44),
        "ink": (242, 240, 232),
        "muted": (156, 172, 166),
        "accent": (218, 176, 86),
        "secondary": (64, 186, 134),
        "positive": (68, 198, 138),
        "negative": (218, 86, 76),
        "grid": (40, 62, 60),
        "ocean": (12, 26, 30),
        "land": (36, 62, 56),
        "land_edge": (118, 152, 128),
        "highlight_wash": (218, 176, 86, 56),
        "camera_language": "steady editorial pans across curves and comparative bars",
        "transition_language": "clean cuts with gold rule wipes",
        "easing_curve": "cubic-bezier(0.22, 1, 0.36, 1)",
        "grain_strength": 4,
        "vignette_strength": 0.36,
        "border_style": "top_accent_bar",
    },
    "editorial_newsroom": {
        "label": "Editorial Newsroom",
        "description": (
            "High-contrast broadcast navy canvas with crisp white display type, "
            "signal-amber source badges, red breaking accents, and clean rules."
        ),
        "headline_family": "sans",
        "background_mode": "newsroom_bars",
        "bg": (12, 18, 30),
        "bg_alt": (22, 32, 52),
        "panel": (22, 30, 48),
        "panel_alt": (30, 42, 66),
        "ink": (248, 250, 252),
        "muted": (168, 180, 198),
        "accent": (236, 68, 60),
        "secondary": (242, 186, 58),
        "positive": (56, 196, 128),
        "negative": (236, 68, 60),
        "grid": (44, 58, 84),
        "ocean": (14, 26, 44),
        "land": (42, 58, 82),
        "land_edge": (128, 154, 186),
        "highlight_wash": (242, 186, 58, 62),
        "camera_language": "brisk punch-ins, clean graphic slides, rapid map locates",
        "transition_language": "broadcast hard cuts and directional bar wipes",
        "easing_curve": "cubic-bezier(0.2, 0.9, 0.25, 1)",
        "grain_strength": 2,
        "vignette_strength": 0.26,
        "border_style": "broadcast_bar",
    },
    "space_cosmos": {
        "label": "Deep Space Observatory",
        "description": (
            "Ultra-deep indigo observatory canvas with fine star dust, silver "
            "typography, solar amber accents, and aurora-teal data tracks."
        ),
        "headline_family": "sans",
        "background_mode": "starfield",
        "bg": (8, 10, 22),
        "bg_alt": (18, 20, 42),
        "panel": (18, 22, 40),
        "panel_alt": (26, 32, 56),
        "ink": (240, 242, 248),
        "muted": (154, 162, 188),
        "accent": (244, 178, 72),
        "secondary": (84, 206, 214),
        "positive": (84, 212, 164),
        "negative": (232, 86, 86),
        "grid": (40, 46, 76),
        "ocean": (10, 14, 30),
        "land": (38, 44, 72),
        "land_edge": (126, 142, 188),
        "highlight_wash": (244, 178, 72, 54),
        "camera_language": "slow orbital glides and smooth deep-zoom reveals",
        "transition_language": "long atmospheric dissolves and light-streak cuts",
        "easing_curve": "cubic-bezier(0.22, 1, 0.36, 1)",
        "grain_strength": 3,
        "vignette_strength": 0.45,
        "border_style": "corner_brackets",
    },
}

DEFAULT_THEME = "dark_cinematic_editorial"


# ---- Deterministic easing functions (state is a pure function of t in [0, 1]) ----

def clamp01(t: float) -> float:
    return 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))


def ease_out_cubic(t: float) -> float:
    u = 1.0 - clamp01(t)
    return 1.0 - u * u * u


def ease_out_quint(t: float) -> float:
    u = 1.0 - clamp01(t)
    return 1.0 - u * u * u * u * u


def ease_in_out_cubic(t: float) -> float:
    x = clamp01(t)
    return 4.0 * x * x * x if x < 0.5 else 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


def ease_out_expo(t: float) -> float:
    x = clamp01(t)
    return 1.0 if x >= 1.0 else 1.0 - (2.0 ** (-10.0 * x))


def ease_out_back(t: float, overshoot: float = 1.35) -> float:
    x = clamp01(t)
    c3 = overshoot + 1.0
    return 1.0 + c3 * ((x - 1.0) ** 3) + overshoot * ((x - 1.0) ** 2)


# ---- Color & hex helpers ----

def rgb_hex(color: tuple[int, ...] | list[int]) -> str:
    r, g, b = int(color[0]), int(color[1]), int(color[2])
    return f"#{r:02x}{g:02x}{b:02x}"


def _parse_hex(value: str) -> tuple[int, int, int] | None:
    text = str(value or "").strip().lstrip("#")
    if len(text) == 3 and all(c in "0123456789abcdefABCDEF" for c in text):
        text = "".join(c * 2 for c in text)
    if len(text) == 6 and all(c in "0123456789abcdefABCDEF" for c in text):
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    return None


def contrast_ratio(c1: tuple[int, ...], c2: tuple[int, ...]) -> float:
    """WCAG relative-luminance contrast ratio between two RGB colors."""
    def _lum(rgb):
        vals = []
        for ch in rgb[:3]:
            s = max(0.0, min(1.0, float(ch) / 255.0))
            vals.append(s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4)
        return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]

    l1, l2 = _lum(c1), _lum(c2)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


# ---- Typography resolution ----

@functools.lru_cache(maxsize=None)
def _first_font(candidates: tuple[str, ...]) -> str:
    for path in candidates:
        if Path(path).is_file():
            return path
    return ""


def load_headline_font(size: int, text: str = "", style: dict[str, Any] | None = None,
                       bold: bool = True):
    """Editorial headline font honoring Devanagari script fallback."""
    if contains_devanagari(text):
        return _core_load_font(size, bold=bold, text=text)
    family = (style or {}).get("headline_family", "sans")
    if family == "serif":
        found = _first_font(_SERIF_BOLD if bold else _SERIF_REGULAR)
        if found:
            from PIL import ImageFont
            try:
                return ImageFont.truetype(found, int(size))
            except OSError:
                pass
    return _core_load_font(size, bold=bold, text=text)


def load_body_font(size: int, text: str = "", bold: bool = False):
    """Crisp readable body/label font honoring Devanagari script fallback."""
    return _core_load_font(size, bold=bold, text=text)


def load_mono_font(size: int, text: str = ""):
    """Tabular monospace font for coordinates, dates, and numeric readouts."""
    if contains_devanagari(text):
        return _core_load_font(size, bold=False, text=text)
    found = _first_font(_MONO_REGULAR)
    if found:
        from PIL import ImageFont
        try:
            return ImageFont.truetype(found, int(size))
        except OSError:
            pass
    return _core_load_font(size, bold=False, text=text)


# ---- Topic-to-style dynamic resolver ----

_STYLE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("editorial_newsroom", (
        "breaking", "news", "headline", "election", "summit", "minister",
        "parliament", "announcement", "live update", "current affairs",
    )),
    ("space_cosmos", (
        "space", "telescope", "hubble", "james webb", "nasa", "isro", "mars",
        "galaxy", "black hole", "orbit", "satellite", "cosmos", "planet", "moon",
    )),
    ("economic_ledger", (
        "economy", "economic", "gdp", "inflation", "market", "trade", "tariff",
        "finance", "currency", "industrial growth", "miracle", "wealth", "bank",
        "debt", "stock", "export", "manufacturing", "semiconductor",
    )),
    ("vintage_archival_paper", (
        "dynasty", "empire", "ancient", "medieval", "silk road", "chronicle",
        "revolution", "century", "treaty", "colony", "archaeolog", "manuscript",
        "rise of", "archive", "independence", "kingdom", "civilization",
    )),
    ("science_blueprint", (
        "physics", "quantum", "chemistry", "engineering", "microwave", "wave",
        "magnet", "circuit", "laser", "turbine", "engine", "reactor", "atom",
        "molecule", "crystal", "optics", "electromagnet", "fluid", "algorithm",
        "hydraulic", "telescope mirror", "science", "technology",
    )),
    ("dark_cinematic_editorial", (
        "war", "history", "geopolitic", "disaster", "chernobyl", "cold war",
        "rebirth", "japan", "investigation", "biography", "mystery", "conflict",
        "crisis", "tragedy", "secret", "submarine", "nuclear",
    )),
)


def _select_theme_id(topic: str, category: str, pipeline: str,
                     style_override: str | None) -> str:
    if style_override:
        key = str(style_override).strip().lower().replace("-", "_").replace(" ", "_")
        if key in THEMES:
            return key
    pipe = str(pipeline or "").strip().lower()
    if pipe in {"news", "daily_news", "news_short"}:
        return "editorial_newsroom"
    haystack = f"{topic or ''} {category or ''}".casefold()
    scores = {theme: 0 for theme in THEMES}
    for theme, words in _STYLE_KEYWORDS:
        for word in words:
            if re.search(r"\b" + re.escape(word), haystack):
                scores[theme] += 2 if len(word) >= 6 else 1
    best_theme = max(scores, key=lambda name: scores[name])
    if scores[best_theme] > 0:
        return best_theme
    cat = str(category or "").strip().lower()
    if cat in {"science", "physics", "engineering", "technology", "education"}:
        return "science_blueprint"
    if cat in {"economics", "finance", "business"}:
        return "economic_ledger"
    if cat in {"history", "biography", "geography"}:
        return "vintage_archival_paper"
    if cat in {"current_affairs", "news"}:
        return "editorial_newsroom"
    return DEFAULT_THEME


def resolve_style_bible(topic: str = "", category: str = "",
                        pipeline: str = "documentary",
                        *, brand_colors: list[str] | str | None = None,
                        style_override: str | None = None) -> dict[str, Any]:
    """Resolve one consistent project-wide Visual Style Bible."""
    theme_id = _select_theme_id(topic, category, pipeline, style_override)
    base = dict(THEMES[theme_id])
    # Allow explicit creator brand accent override when readable.
    overrides: list[tuple[int, int, int]] = []
    if isinstance(brand_colors, str):
        parts = re.findall(r"#[0-9a-fA-F]{3,6}", brand_colors)
        overrides = [c for c in (_parse_hex(p) for p in parts) if c is not None]
    elif isinstance(brand_colors, (list, tuple)):
        overrides = [c for c in (_parse_hex(p) for p in brand_colors) if c is not None]
    if overrides:
        candidate = overrides[0]
        if contrast_ratio(candidate, base["bg"]) >= 2.6:
            base["accent"] = candidate
            base["highlight_wash"] = (*candidate, 58)
        if len(overrides) > 1 and contrast_ratio(overrides[1], base["bg"]) >= 2.6:
            base["secondary"] = overrides[1]

    pipe = str(pipeline or "documentary").strip().lower()
    is_vertical = pipe in {"shorts", "news", "daily_news", "news_short"}
    return {
        "schema_version": 1,
        "theme_id": theme_id,
        "pipeline": pipe,
        "aspect": "9:16" if is_vertical else "16:9",
        "layout_grid": {
            "columns": 6 if is_vertical else 12,
            "margin_ratio": 0.065 if is_vertical else 0.058,
            "safe_bottom_ratio": 0.16 if is_vertical else 0.09,
        },
        "typography": {
            "headline_family": base["headline_family"],
            "body_family": "Noto Sans / Noto Sans Devanagari",
            "mono_family": "DejaVu Sans Mono",
            "hierarchy": {
                "display_year": "140px bold serif/sans, low-opacity watermark",
                "title": "56-68px bold, <=2 lines",
                "kicker": "22-26px bold uppercase, tracked accent",
                "body": "28-36px regular/semibold, high contrast",
                "caption_footer": "19-22px muted source attribution",
            },
        },
        "visual_density_rules": {
            "max_bullets_per_frame": 4 if is_vertical else 5,
            "max_title_chars": 54 if is_vertical else 82,
            "max_chart_series_points": 12,
            "min_text_bg_contrast_ratio": 4.5,
        },
        "caption_styling": {
            "color": rgb_hex(base["ink"]),
            "accent_word_color": rgb_hex(base["accent"]),
            "panel_color": rgb_hex(base["panel"]),
        },
        "palette_hex": {
            k: rgb_hex(base[k]) for k in (
                "bg", "bg_alt", "panel", "panel_alt", "ink", "muted",
                "accent", "secondary", "positive", "negative", "grid",
                "ocean", "land", "land_edge",
            )
        },
        **base,
    }


def ensure_style(style: dict[str, Any] | None = None,
                 topic: str = "", category: str = "",
                 pipeline: str = "documentary") -> dict[str, Any]:
    """Return a valid Style Bible dict whether caller passed one or None."""
    if isinstance(style, dict) and style.get("theme_id") in THEMES and "bg" in style:
        return style
    if isinstance(style, dict) and style.get("theme_id") in THEMES:
        return resolve_style_bible(topic, category, pipeline, style_override=style["theme_id"])
    return resolve_style_bible(topic, category, pipeline)


# ---- Cached procedural editorial background renderer ----

def _lerp_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    u = clamp01(t)
    return (
        int(round(a[0] + (b[0] - a[0]) * u)),
        int(round(a[1] + (b[1] - a[1]) * u)),
        int(round(a[2] + (b[2] - a[2]) * u)),
    )


@functools.lru_cache(maxsize=16)
def _cached_background(theme_id: str, width: int, height: int,
                       bg_rgb: tuple[int, int, int],
                       bg_alt: tuple[int, int, int],
                       grid_rgb: tuple[int, int, int],
                       accent_rgb: tuple[int, int, int],
                       secondary_rgb: tuple[int, int, int],
                       border_style: str,
                       background_mode: str,
                       grain_strength: int,
                       vignette_strength: float):
    """Build a crisp deterministic background surface once per style+size."""
    from PIL import Image, ImageDraw
    import numpy as np

    # Smooth vertical+diagonal gradient using numpy for millisecond speed.
    yy = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    blend = np.clip(0.68 * yy + 0.32 * np.abs(xx - 0.5) * 1.4, 0.0, 1.0)

    arr = np.empty((height, width, 3), dtype=np.float32)
    for c in range(3):
        arr[:, :, c] = bg_rgb[c] + (bg_alt[c] - bg_rgb[c]) * blend

    # Subtle radial vignette focuses the viewer's eye on the center content.
    dx = (xx - 0.5) * 1.9
    dy = (yy - 0.5) * 1.85
    radius = np.sqrt(dx * dx + dy * dy)
    vig = np.clip((radius - 0.48) / 1.05, 0.0, 1.0) * float(vignette_strength)
    if sum(bg_rgb) > 400:
        # Warm sepia edge darkening on archival paper backgrounds.
        edge_target = np.array([152.0, 126.0, 92.0], dtype=np.float32)
        for c in range(3):
            arr[:, :, c] = arr[:, :, c] * (1.0 - vig) + edge_target[c] * vig
    else:
        arr *= (1.0 - vig)[:, :, None]

    # Deterministic fine editorial film/paper grain.
    if grain_strength > 0:
        rng = np.random.default_rng(abs(hash(theme_id)) % (2**31 - 1) or 42)
        noise = rng.normal(0.0, float(grain_strength) * 0.55, size=(height, width, 1)).astype(np.float32)
        arr += noise

    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")
    draw = ImageDraw.Draw(im, "RGBA")

    # Mode-specific subtle editorial texture.
    step = max(60, min(width, height) // 14)
    if background_mode == "blueprint_grid":
        for x in range(0, width, step):
            alpha = 46 if (x // step) % 4 == 0 else 20
            draw.line((x, 0, x, height), fill=(*grid_rgb, alpha), width=1)
        for y in range(0, height, step):
            alpha = 46 if (y // step) % 4 == 0 else 20
            draw.line((0, y, width, y), fill=(*grid_rgb, alpha), width=1)
    elif background_mode == "editorial_grid":
        for x in range(step, width, step * 2):
            draw.line((x, 0, x, height), fill=(*grid_rgb, 24), width=1)
        for y in range(step, height, step * 2):
            draw.line((0, y, width, y), fill=(*grid_rgb, 22), width=1)
    elif background_mode == "archival_paper":
        # Soft horizontal laid-paper watermark lines.
        for y in range(28, height, 34):
            draw.line((0, y, width, y), fill=(*grid_rgb, 36), width=1)
        # Subtle archival corner crosshairs.
        pad = int(min(width, height) * 0.036)
        draw.rectangle((pad, pad, width - pad, height - pad), outline=(*grid_rgb, 150), width=2)
        draw.rectangle((pad + 7, pad + 7, width - pad - 7, height - pad - 7), outline=(*grid_rgb, 95), width=1)
    elif background_mode == "newsroom_bars":
        draw.rectangle((0, 0, width, max(8, height // 90)), fill=(*accent_rgb, 255))
        draw.rectangle((0, height - max(6, height // 120), width, height), fill=(*secondary_rgb, 210))
        for y in range(step * 2, height, step * 2):
            draw.line((0, y, width, y), fill=(*grid_rgb, 26), width=1)
    elif background_mode == "starfield":
        rng = random.Random(1013904223)
        count = max(80, (width * height) // 16000)
        for _ in range(count):
            sx, sy = rng.randrange(width), rng.randrange(height)
            sr = 1 if rng.random() < 0.8 else 2
            alpha = rng.randint(45, 165)
            draw.ellipse((sx, sy, sx + sr, sy + sr), fill=(232, 238, 252, alpha))

    # Theme-consistent frame border / accent bar.
    pad = int(min(width, height) * 0.036)
    if border_style == "top_accent_bar":
        draw.rectangle((0, 0, width, max(8, height // 110)), fill=(*accent_rgb, 255))
    elif border_style == "corner_brackets":
        ln = int(min(width, height) * 0.032)
        c = (*accent_rgb, 180)
        for (cx, cy, sx, sy) in ((pad, pad, 1, 1), (width - pad, pad, -1, 1),
                                 (pad, height - pad, 1, -1), (width - pad, height - pad, -1, -1)):
            draw.line((cx, cy, cx + sx * ln, cy), fill=c, width=3)
            draw.line((cx, cy, cx, cy + sy * ln), fill=c, width=3)

    return im


def render_background(style: dict[str, Any] | None, size: tuple[int, int]):
    """Return a fresh PIL RGB Image copy of the cached procedural editorial background."""
    s = ensure_style(style)
    w, h = int(size[0]), int(size[1])
    base = _cached_background(
        str(s["theme_id"]), w, h,
        tuple(s["bg"][:3]), tuple(s["bg_alt"][:3]),
        tuple(s["grid"][:3]), tuple(s["accent"][:3]), tuple(s["secondary"][:3]),
        str(s.get("border_style", "top_accent_bar")),
        str(s.get("background_mode", "editorial_grid")),
        int(s.get("grain_strength", 4)),
        float(s.get("vignette_strength", 0.35)),
    )
    return base.copy()
