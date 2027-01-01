"""Configuration with safe defaults.

The v2 stack is opt-in.  It cannot publish publicly, cannot schedule a video,
and never selects a paid provider.  All knobs are read from environment
variables with conservative defaults.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Hard constants: these are safety properties, not user preferences.
PRIVACY_STATUS = "private"
CHANNEL_HANDLE = "@engineeringphysics-n5g"
ALLOWED_CONTENT_TYPES = ("documentary", "news_short", "physics_short")
ALLOWED_PROVIDERS = ("mock", "free")


@dataclass(frozen=True)
class ContentRules:
    width: int
    height: int
    fps: int
    min_duration: float
    max_duration: float
    min_sources: int
    subtitle_max_words: int
    subtitle_max_chars: int
    static_frame_limit: float = 0.92

    @property
    def aspect(self) -> str:
        return "16:9" if self.width > self.height else "9:16"


CONTENT_RULES: dict[str, ContentRules] = {
    "documentary": ContentRules(1920, 1080, 30, 30, 1800, 3, 9, 52, 0.90),
    "news_short": ContentRules(1080, 1920, 30, 25, 60, 2, 7, 42, 0.86),
    "physics_short": ContentRules(1080, 1920, 30, 25, 60, 1, 7, 42, 0.86),
}


def _bounded_int(raw: str | None, *, default: int, low: int = 0, high: int = 5) -> int:
    """Parse an integer knob inside hard bounds (repair attempts are capped)."""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(low, min(value, high))


@dataclass
class V2Config:
    enabled: bool = False
    demo_mode: bool = True
    provider: str = "mock"
    upload_enabled: bool = False
    language: str = "english"
    subtitle_language: str = "english"
    output_dir: Path = field(default_factory=lambda: ROOT / "build" / "v2")
    ffmpeg_binary: str = "ffmpeg"
    ffprobe_binary: str = "ffprobe"
    tts_voice: str = "en-IN-PrabhatNeural"
    hindi_voice: str = "hi-IN-MadhurNeural"
    pronunciation_map: dict[str, str] = field(default_factory=dict)
    target_lufs: float = -16.0
    true_peak_dbfs: float = -1.5
    blender_binary: str = "blender"
    blender_backend: str = "blender"
    visual_manifest: str = ""
    animation_mode: str = "off"
    failure_webhook: str = ""
    request_timeout_seconds: float = 20.0
    ffmpeg_timeout_seconds: float = 300.0
    repair_attempts: int = 2
    rules: dict[str, ContentRules] = field(default_factory=lambda: dict(CONTENT_RULES))

    @classmethod
    def from_env(cls, env: dict | None = None) -> "V2Config":
        e = dict(os.environ if env is None else env)
        raw_map = e.get("PV2_PRONUNCIATION_MAP", "").strip()
        try:
            pronunciation = json.loads(raw_map) if raw_map else {}
        except ValueError:
            pronunciation = {}
        return cls(
            enabled=e.get("PV2_ENABLED", "0").strip().lower() in {"1", "true", "yes"},
            demo_mode=e.get("PV2_DEMO_MODE", "1").strip().lower() in {"1", "true", "yes"},
            provider=(e.get("PV2_PROVIDER", "mock") or "mock").strip().lower(),
            upload_enabled=e.get("PV2_UPLOAD", "0").strip().lower() in {"1", "true", "yes"},
            language=(e.get("PV2_LANGUAGE", "english") or "english").strip().lower(),
            subtitle_language=(e.get("PV2_SUBTITLE_LANGUAGE", "english") or "english").strip().lower(),
            output_dir=Path(e.get("PV2_OUTPUT_DIR") or (ROOT / "build" / "v2")),
            ffmpeg_binary=e.get("FFMPEG_BINARY", "ffmpeg"),
            ffprobe_binary=e.get("FFPROBE_BINARY", "ffprobe"),
            tts_voice=e.get("PV2_TTS_VOICE", "en-IN-PrabhatNeural"),
            hindi_voice=e.get("PV2_HINDI_VOICE", "hi-IN-MadhurNeural"),
            pronunciation_map=pronunciation if isinstance(pronunciation, dict) else {},
            blender_binary=e.get("PV2_BLENDER_BINARY", "blender"),
            blender_backend=e.get("PV2_BLENDER_BACKEND", "blender"),
            visual_manifest=e.get("PV2_VISUAL_MANIFEST", ""),
            animation_mode=e.get("PV2_ANIMATION_MODE", "off").strip().lower(),
            failure_webhook=e.get("PV2_FAILURE_WEBHOOK", ""),
            repair_attempts=_bounded_int(e.get("PV2_REPAIR_ATTEMPTS", "2"), default=2),
        )

    def assert_safe(self) -> None:
        """Fail closed on any configuration that could violate the brief."""
        if self.animation_mode not in {"off", "auto_strict"}:
            raise ValueError("animation mode must be off or auto_strict")
        if self.blender_backend not in {"blender", "bpy"}:
            raise ValueError("unsupported Blender backend")
        if self.provider not in ALLOWED_PROVIDERS:
            raise ValueError(f"provider {self.provider!r} is not in the free/mock allow-list")
        if self.subtitle_language not in {"english", "hindi", "hinglish"}:
            raise ValueError("v2 subtitles must be english, hindi or hinglish")
        if not 0 <= self.repair_attempts <= 5:
            raise ValueError("repair_attempts must be between 0 and 5 (never unlimited)")
        if self.language not in {"english", "hinglish", "hindi"}:
            raise ValueError(f"unsupported narration language {self.language!r}")
        for content_type in ALLOWED_CONTENT_TYPES:
            if content_type not in self.rules:
                raise ValueError(f"missing content rules for {content_type}")
        if PRIVACY_STATUS != "private":
            raise ValueError("v2 privacy constant must remain private")

    def rules_for(self, content_type: str) -> ContentRules:
        if content_type not in self.rules:
            raise ValueError(f"unknown content type {content_type!r}")
        return self.rules[content_type]
