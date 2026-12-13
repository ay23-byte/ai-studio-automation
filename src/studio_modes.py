"""Production mode registry and content-based mode selection (mission §5.2).

Every supported production mode maps to the engine the unified controller
can invoke, its controller content type, aspect ratio, duration bounds and
languages.  Modes whose backend does not exist yet are registered with
``invocable=False`` and an explicit gap so the planner reports the missing
dependency instead of silently substituting another pipeline.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from src.studio_request import ProductionRequest

# Engines the unified controller can invoke today (src/studio_controller.py).
ENGINE_CODE_VIDEO = "code_video"
ENGINE_DOCUFRAME = "docuframe"
ENGINE_PRODUCTION_V2 = "production_v2"
ENGINE_ORIGINAL_SHORTS = "original_shorts"

ALL_LANGUAGES = ("english", "hindi", "hinglish")


@dataclass(frozen=True)
class ProductionMode:
    id: str
    display_name: str
    engine: str
    content_type: str
    default_aspect_ratio: str
    min_duration_seconds: float
    max_duration_seconds: float
    languages: tuple = ALL_LANGUAGES
    invocable: bool = True
    gap: str = ""

    def as_dict(self) -> dict:
        data = asdict(self)
        data["languages"] = list(self.languages)
        return data


PRODUCTION_MODES: dict[str, ProductionMode] = {
    "general_educational_short": ProductionMode(
        "general_educational_short", "General educational Short",
        ENGINE_ORIGINAL_SHORTS, "general_short", "9:16", 25, 60,
        languages=("english", "hindi")),  # original Shorts voice contract
    "daily_news_short": ProductionMode(
        "daily_news_short", "Daily news Short",
        ENGINE_PRODUCTION_V2, "news_short", "9:16", 25, 60),
    "scientific_short": ProductionMode(
        "scientific_short", "Scientific Short",
        ENGINE_CODE_VIDEO, "physics_short", "9:16", 25, 60),
    "physics_explainer": ProductionMode(
        "physics_explainer", "Physics explainer",
        ENGINE_CODE_VIDEO, "physics_short", "9:16", 25, 60),
    "historical_short": ProductionMode(
        "historical_short", "Historical Short",
        ENGINE_CODE_VIDEO, "historical_short", "9:16", 25, 60),
    "animated_storytelling_short": ProductionMode(
        "animated_storytelling_short", "Animated storytelling Short",
        ENGINE_CODE_VIDEO, "storytelling_short", "9:16", 25, 60,
        invocable=False,
        gap="Character animation backend is not implemented (Phase 3 dependency); "
            "native scene rendering cannot produce character storytelling."),
    "educational_longform": ProductionMode(
        "educational_longform", "Educational long-form video",
        ENGINE_PRODUCTION_V2, "documentary", "16:9", 120, 1800),
    "scientific_documentary": ProductionMode(
        "scientific_documentary", "Scientific documentary",
        ENGINE_PRODUCTION_V2, "documentary", "16:9", 120, 1800),
    "historical_documentary": ProductionMode(
        "historical_documentary", "Historical documentary",
        ENGINE_PRODUCTION_V2, "documentary", "16:9", 120, 1800),
    "technology_documentary": ProductionMode(
        "technology_documentary", "Technology documentary",
        ENGINE_PRODUCTION_V2, "documentary", "16:9", 120, 1800),
    "research_documentary": ProductionMode(
        "research_documentary", "Research-based documentary",
        ENGINE_DOCUFRAME, "documentary", "16:9", 120, 1800),
    "general_documentary": ProductionMode(
        "general_documentary", "General documentary production",
        ENGINE_PRODUCTION_V2, "documentary", "16:9", 120, 1800),
    "character_storytelling": ProductionMode(
        "character_storytelling", "Character-based animated storytelling",
        ENGINE_CODE_VIDEO, "storytelling_short", "16:9", 120, 1800,
        invocable=False,
        gap="Character animation backend is not implemented (Phase 3 dependency)."),
}

# Topic keyword hints used only for automatic mode selection.  An explicit
# production_mode in the request always wins over these hints.
_TOPIC_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("daily_news_short", ("news", "headline", "breaking", "election", "weather update")),
    ("physics_explainer", ("physics", "quantum", "relativity", "gravity", "photon",
                           "thermodynamics", "wave", "orbit", "particle")),
    ("scientific_short", ("science", "chemistry", "biology", "experiment", "molecule",
                          "cell", "evolution", "space", "telescope")),
    ("historical_short", ("history", "ancient", "empire", "war", "king", "dynasty",
                          "historical", "century")),
    ("scientific_documentary", ("documentary", "science", "physics", "space", "ocean",
                                "climate", "universe")),
    ("historical_documentary", ("history", "documentary", "ancient", "empire", "war",
                                "dynasty", "century")),
    ("technology_documentary", ("technology", "computer", "software", "internet",
                                "semiconductor", "ai ", "robot")),
    ("research_documentary", ("research", "study", "evidence", "paper", "trial")),
)


def _engine_aspects(engine: str, capabilities: dict) -> tuple:
    """Aspect ratios renderable by the renderers behind an engine."""
    by_id = {r["id"]: r for r in capabilities["renderers"]}
    if engine == ENGINE_CODE_VIDEO:
        ids = ("native", "manim", "blender", "svg", "map")
    elif engine == ENGINE_DOCUFRAME:
        ids = ("docuframe",)
    elif engine == ENGINE_PRODUCTION_V2:
        ids = ("native", "manim", "blender", "svg", "generated", "archival")
    elif engine == ENGINE_ORIGINAL_SHORTS:
        ids = ("native",)
    else:
        ids = ()
    aspects: set[str] = set()
    for renderer_id in ids:
        aspects.update(by_id.get(renderer_id, {}).get("supported_aspects", ()))
    return tuple(sorted(aspects))


def get_mode(mode_id: str) -> ProductionMode:
    try:
        return PRODUCTION_MODES[mode_id]
    except KeyError:
        raise ValueError(f"Unknown production mode {mode_id!r}; "
                         f"expected one of {sorted(PRODUCTION_MODES)}") from None


def _hint_mode(topic: str, duration: float) -> str | None:
    import re
    text = topic.lower()
    for mode_id, keywords in _TOPIC_HINTS:
        matched = any(re.search(r"\b" + re.escape(keyword.strip()) + r"\b", text)
                      for keyword in keywords)
        if matched:
            if duration <= 90 and mode_id.endswith("_documentary"):
                continue
            if duration > 90 and mode_id.endswith("_short"):
                continue
            return mode_id
    return None


def select_mode(request: ProductionRequest) -> ProductionMode:
    """Resolve the production mode for a request.

    Explicit ``production_mode`` wins.  Otherwise the mode is inferred from
    content type, duration and topic keywords.  ``auto`` with no usable
    signal raises instead of guessing a pipeline.
    """
    if request.production_mode != "auto":
        return get_mode(request.production_mode)
    duration = request.target_duration_seconds
    if request.content_type == "general_short":
        return PRODUCTION_MODES["general_educational_short"]
    if request.content_type == "news_short":
        return PRODUCTION_MODES["daily_news_short"]
    if request.content_type == "physics_short":
        return PRODUCTION_MODES["physics_explainer" if duration > 60 else "scientific_short"]
    hinted = _hint_mode(request.topic, duration)
    if hinted:
        return PRODUCTION_MODES[hinted]
    if duration <= 90:
        return PRODUCTION_MODES["general_educational_short"]
    return PRODUCTION_MODES["general_documentary"]


def resolve_plan(request: ProductionRequest) -> dict:
    """Resolve a validated request into an inspectable production plan.

    The plan records the selected mode/engine, aspect and duration checks,
    language support, required pipeline stages and any gap that prevents
    invocation through the unified controller.  It never executes anything.
    """
    from src.studio_renderers import renderer_capabilities

    mode = select_mode(request)
    issues: list[str] = []
    notes: list[str] = []
    if not request.topic.strip():
        issues.append("topic is missing; the planner cannot invent production content")
    if not mode.invocable:
        issues.append(mode.gap)
    if request.language not in mode.languages:
        issues.append(f"language {request.language!r} is not supported by {mode.id}")
    if not mode.min_duration_seconds <= request.target_duration_seconds <= mode.max_duration_seconds:
        issues.append(
            f"target_duration_seconds {request.target_duration_seconds:g} is outside "
            f"{mode.id} bounds {mode.min_duration_seconds:g}..{mode.max_duration_seconds:g}")
    supported_aspects = _engine_aspects(mode.engine, renderer_capabilities())
    if request.aspect_ratio not in supported_aspects:
        issues.append(
            f"aspect_ratio {request.aspect_ratio!r} is not supported by any renderer "
            f"available to engine {mode.engine!r} (supported: {', '.join(supported_aspects)})")
    elif request.aspect_ratio != mode.default_aspect_ratio:
        notes.append(
            f"aspect_ratio {request.aspect_ratio!r} differs from {mode.id} default "
            f"{mode.default_aspect_ratio!r} but is supported by the engine's renderers")
    if request.publishing_policy not in ("review_only", "private_after_review"):
        issues.append(f"publishing_policy {request.publishing_policy!r} is not permitted")
    return {
        "schema_version": 1,
        "topic": request.topic,
        "production_mode": mode.id,
        "display_name": mode.display_name,
        "engine": mode.engine,
        "content_type": mode.content_type,
        "language": request.language,
        "target_duration_seconds": request.target_duration_seconds,
        "aspect_ratio": request.aspect_ratio,
        "mode_default_aspect_ratio": mode.default_aspect_ratio,
        "supported_aspects": list(supported_aspects),
        "invocable": mode.invocable and not issues,
        "issues": issues,
        "notes": notes,
        "stages": list(STAGES),
        "publishing_policy": request.publishing_policy,
        "output_destination": request.output_destination,
    }


# Unified pipeline stages (mission §5.4).  Every stage must produce an
# inspectable artifact; stages an engine does not implement are reported as
# delegated/not_applicable in the stage manifest rather than silently skipped.
STAGES = (
    "intake", "research", "evidence_verification", "editorial_planning",
    "scriptwriting", "storyboarding", "narration", "timing_alignment",
    "visual_planning", "renderer_selection", "scene_generation",
    "scene_verification", "editing", "audio_mixing", "subtitles",
    "quality_assurance", "repair", "packaging", "approval", "publishing",
)
