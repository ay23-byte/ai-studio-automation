"""Versioned production request contract for the unified studio controller.

Schema v2 is the structured production request described by mission §5.1:
topic, content type, language, target duration, audience, visual style,
aspect ratio, narration preferences, research requirements, quality
requirements, output destination, resource budget and publishing policy.

Schema v1 job specifications (``{"version": 1, "mode": ..., "inputs": ...}``)
remain accepted by :mod:`src.studio_controller` for compatibility and can be
migrated to v2 with :func:`migrate_v1_job`.  Migration never invents a topic:
a v1 spec without one migrates to an empty topic, which the planner reports
as a missing requirement instead of silently fabricating content.

No publishing path is enabled by this module.  ``publishing_policy`` only
records intent; the controller always stops at review.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SCHEMA_VERSION = 2

LANGUAGES = ("english", "hindi", "hinglish")
LANGUAGE_CODES = {
    "en": "english", "english": "english",
    "hi": "hindi", "hindi": "hindi",
    "hinglish": "hinglish",
}
ASPECT_RATIOS = ("9:16", "16:9", "1:1")
PUBLISHING_POLICIES = ("review_only", "private_after_review")
VOICE_GENDERS = ("male", "female")
NARRATION_PROVIDERS = ("auto", "edge", "chatterbox")

# Mission §5.2: short-form to 30-minute documentaries.
MIN_DURATION_SECONDS = 5
MAX_DURATION_SECONDS = 1800

MAX_TOPIC_LENGTH = 500
MAX_TEXT_LENGTH = 200


def normalize_language(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("language must be a string")
    code = LANGUAGE_CODES.get(value.strip().lower())
    if code is None:
        raise ValueError(f"Unsupported language {value!r}; expected one of {LANGUAGES}")
    return code


def normalize_aspect_ratio(value: Any) -> str:
    if not isinstance(value, str) or value.strip() not in ASPECT_RATIOS:
        raise ValueError(f"Unsupported aspect ratio {value!r}; expected one of {ASPECT_RATIOS}")
    return value.strip()


def _bounded_text(value: Any, name: str, *, default: str, maximum: int = MAX_TEXT_LENGTH) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError(f"{name} must be a string of at most {maximum} characters")
    return value


def _object(value: Any, name: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


@dataclass
class ProductionRequest:
    """Validated structured production request (schema v2)."""

    topic: str
    schema_version: int = SCHEMA_VERSION
    production_mode: str = "auto"
    content_type: str = ""
    language: str = "english"
    target_duration_seconds: float = 60.0
    audience: str = "general"
    visual_style: str = "clean educational"
    aspect_ratio: str = "9:16"
    narration: dict = field(default_factory=dict)
    research: dict = field(default_factory=dict)
    quality: dict = field(default_factory=dict)
    output_destination: str = "build/studio"
    resource_budget: dict = field(default_factory=dict)
    publishing_policy: str = "review_only"
    inputs: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    migrated_from: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def validate_request(data: Any) -> ProductionRequest:
    """Validate a raw mapping as a schema v2 production request."""
    if not isinstance(data, dict):
        raise ValueError("Production request must be a JSON object")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Unsupported production request schema_version {data.get('schema_version')!r}; expected {SCHEMA_VERSION}")
    allowed = {"schema_version", "topic", "production_mode", "content_type", "language",
               "target_duration_seconds", "audience", "visual_style", "aspect_ratio",
               "narration", "research", "quality", "output_destination",
               "resource_budget", "publishing_policy", "inputs", "options",
               "migrated_from"}
    unknown = set(data) - allowed
    if unknown:
        raise ValueError(f"Unknown production request fields: {sorted(unknown)}")

    topic = data.get("topic")
    if not isinstance(topic, str) or not 1 <= len(topic.strip()) <= MAX_TOPIC_LENGTH:
        raise ValueError("topic must be a string of 1..500 characters")

    duration = data.get("target_duration_seconds", 60.0)
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        raise ValueError("target_duration_seconds must be a number")
    if not MIN_DURATION_SECONDS <= float(duration) <= MAX_DURATION_SECONDS:
        raise ValueError(
            f"target_duration_seconds must be within {MIN_DURATION_SECONDS}..{MAX_DURATION_SECONDS}")

    narration = _object(data.get("narration"), "narration")
    voice_gender = narration.get("voice_gender", "male")
    if voice_gender not in VOICE_GENDERS:
        raise ValueError(f"narration.voice_gender must be one of {VOICE_GENDERS}")
    provider = narration.get("provider", "auto")
    if provider not in NARRATION_PROVIDERS:
        raise ValueError(f"narration.provider must be one of {NARRATION_PROVIDERS}")

    research = _object(data.get("research"), "research")
    min_sources = research.get("min_sources", 1)
    if isinstance(min_sources, bool) or not isinstance(min_sources, int) or not 0 <= min_sources <= 50:
        raise ValueError("research.min_sources must be an integer in 0..50")
    for flag in ("require_primary", "allow_discovery"):
        if flag in research and not isinstance(research[flag], bool):
            raise ValueError(f"research.{flag} must be a boolean")

    quality = _object(data.get("quality"), "quality")
    if "require_captions" in quality and not isinstance(quality["require_captions"], bool):
        raise ValueError("quality.require_captions must be a boolean")
    if "min_quality" in quality and quality["min_quality"] not in ("PASS", "REVIEW"):
        raise ValueError("quality.min_quality must be PASS or REVIEW")

    budget = _object(data.get("resource_budget"), "resource_budget")
    for key in ("max_wall_clock_seconds", "max_disk_mb"):
        if key in budget and (isinstance(budget[key], bool)
                              or not isinstance(budget[key], (int, float)) or budget[key] <= 0):
            raise ValueError(f"resource_budget.{key} must be a positive number")

    policy = data.get("publishing_policy", "review_only")
    if policy not in PUBLISHING_POLICIES:
        raise ValueError(f"publishing_policy must be one of {PUBLISHING_POLICIES}")

    destination = data.get("output_destination", "build/studio")
    if not isinstance(destination, str) or not destination or len(destination) > 240:
        raise ValueError("output_destination must be a non-empty relative path string")
    if destination.startswith(("/", "\\")) or ".." in destination.replace("\\", "/").split("/"):
        raise ValueError("output_destination must stay inside the workspace")

    mode = data.get("production_mode", "auto")
    if not isinstance(mode, str) or not mode or len(mode) > 80:
        raise ValueError("production_mode must be a non-empty string")

    content_type = data.get("content_type", "")
    if not isinstance(content_type, str) or len(content_type) > 80:
        raise ValueError("content_type must be a string")

    inputs = _object(data.get("inputs"), "inputs")
    options = _object(data.get("options"), "options")
    for name, value in inputs.items():
        if not isinstance(name, str) or not name or len(name) > 80:
            raise ValueError("input names must be short strings")
        if name != "discover" and not isinstance(value, (str, bool)):
            raise ValueError(f"input {name!r} must be a path string or boolean flag")
    for name, value in options.items():
        if not isinstance(name, str) or not name or len(name) > 80:
            raise ValueError("option names must be short strings")
        if not isinstance(value, (str, bool, int, float)):
            raise ValueError(f"option {name!r} must be a scalar")

    return ProductionRequest(
        topic=topic.strip(),
        production_mode=mode,
        content_type=content_type,
        language=normalize_language(data.get("language", "english")),
        target_duration_seconds=float(duration),
        audience=_bounded_text(data.get("audience"), "audience", default="general"),
        visual_style=_bounded_text(data.get("visual_style"), "visual_style",
                                   default="clean educational"),
        aspect_ratio=normalize_aspect_ratio(data.get("aspect_ratio", "9:16")),
        narration={"voice_gender": voice_gender, "provider": provider,
                   **{k: v for k, v in narration.items()
                      if k not in ("voice_gender", "provider")}},
        research={"min_sources": min_sources,
                  "require_primary": bool(research.get("require_primary", False)),
                  "allow_discovery": bool(research.get("allow_discovery", False))},
        quality={"require_captions": bool(quality.get("require_captions", True)),
                 "min_quality": quality.get("min_quality", "PASS")},
        output_destination=destination,
        resource_budget=dict(budget),
        publishing_policy=policy,
        inputs=dict(inputs),
        options=dict(options),
        migrated_from=str(data.get("migrated_from", "")),
    )


def migrate_v1_job(job: Any) -> ProductionRequest:
    """Migrate a schema v1 controller job spec to a v2 production request.

    The v1 ``mode``/``content_type``/``inputs``/``options`` are preserved so
    the migrated request invokes exactly the same engine path.  Fields v1
    never had (topic, language, duration, aspect) take safe defaults; an
    absent topic stays empty and is reported by the planner as missing.
    """
    if not isinstance(job, dict) or job.get("version") != 1:
        raise ValueError("Expected a schema v1 job specification")
    inputs = job.get("inputs") if isinstance(job.get("inputs"), dict) else {}
    options = job.get("options") if isinstance(job.get("options"), dict) else {}
    topic = ""
    if isinstance(inputs.get("topic"), str):
        topic = inputs["topic"]
    language = "english"
    if isinstance(options.get("language"), str):
        language = options["language"]
    content_type = job.get("content_type", "")
    if content_type == "documentary":
        aspect, duration = "16:9", 600.0
    elif content_type == "general_short":
        aspect, duration = "9:16", 45.0
    else:
        aspect, duration = "9:16", 45.0
    return ProductionRequest(
        topic=topic,
        production_mode="auto",
        content_type=str(content_type),
        language=language,
        target_duration_seconds=duration,
        aspect_ratio=aspect,
        inputs=dict(inputs),
        options=dict(options),
        migrated_from="v1",
    )
