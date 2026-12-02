"""Generate real, non-publishing Chatterbox Hinglish audio for each production pipeline."""
import argparse
import json
import os
import sys
from pathlib import Path

# When this file is executed directly, Python puts scripts/ (not the repository
# root) at sys.path[0]. Add the project root so the core package is importable.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from core.voice import synthesise

def _parse_args():
    parser = argparse.ArgumentParser(description="Generate and verify a real Chatterbox Hinglish validation sample.")
    return parser.parse_args()


_parse_args()  # Supports the repository-wide --help entry-point smoke test.
PIPELINE = os.environ.get("VALIDATION_PIPELINE")
if not PIPELINE:
    raise SystemExit("Set VALIDATION_PIPELINE to general_shorts, daily_news, or longform_documentary.")
OUT = Path("validation-audio") / PIPELINE
OUT.mkdir(parents=True, exist_ok=True)

SAMPLES = {
    "general_shorts": "आज हम quantum physics का एक interesting concept समझेंगे. This experiment shows how energy changes in a real physical system.",
    "daily_news": "आज की बड़ी खबर science और technology से जुड़ी है. Researchers ने एक new discovery announce की है, और इसके real-world impact को समझना ज़रूरी है.",
    "longform_documentary": "इस documentary में हम superconductivity की पूरी कहानी समझेंगे. First, we will explore the basic physics, फिर देखेंगे कि zero electrical resistance कैसे possible होता है.",
}
if PIPELINE not in SAMPLES:
    raise SystemExit(f"Unknown validation pipeline: {PIPELINE}")

DELIVERY_PROFILES = {
    "general_shorts": {"name": "general_shorts", "speed": "1.06", "pause_scale": "0.85"},
    "daily_news": {"name": "daily_news", "speed": "1.00", "pause_scale": "0.90"},
    "longform_documentary": {"name": "longform_documentary", "speed": "0.90", "pause_scale": "1.4"},
}
profile = DELIVERY_PROFILES[PIPELINE]

os.environ.update({
    "TTS_ENGINE": "chatterbox",
    "TTS_REQUIRE_ENGINE": "chatterbox",
    "ALLOW_CHATTERBOX_ON_CI": "true",
    "NVIDIA_TTS_ENABLED": "0",
    "TTS_REJECT_ROBOTIC_FALLBACK": "1",
    "CHATTERBOX_TORCH_THREADS": "2",
    "CHATTERBOX_TORCH_INTEROP_THREADS": "1",
    "CHATTERBOX_PLAYBACK_SPEED": profile["speed"],
    "TTS_DELIVERY_PROFILE": profile["name"],
    "TTS_PAUSE_SCALE": profile["pause_scale"],
    "CHATTERBOX_CACHE_DIR": str(OUT / "cache"),
})

audio, timings = synthesise(SAMPLES[PIPELINE], OUT, language="hinglish", gender="male")
report_path = OUT / "narration_synthesis_report.json"
report = json.loads(report_path.read_text(encoding="utf-8"))
if report.get("actual_engine") != "chatterbox":
    raise SystemExit(f"{PIPELINE}: expected Chatterbox, got {report.get('actual_engine')!r}")
if report.get("fallback_reason"):
    raise SystemExit(f"{PIPELINE}: unexpected fallback: {report['fallback_reason']}")
if report.get("delivery_profile") != profile["name"]:
    raise SystemExit(f"{PIPELINE}: wrong delivery profile: {report.get('delivery_profile')!r}")
if abs(float(report.get("playback_speed", 0)) - float(profile["speed"])) > 1e-6:
    raise SystemExit(f"{PIPELINE}: wrong playback speed: {report.get('playback_speed')!r}")
if not audio.is_file() or audio.stat().st_size < 4096:
    raise SystemExit(f"{PIPELINE}: audio file missing or implausibly small: {audio}")
if report.get("speech_seconds", 0) < 2:
    raise SystemExit(f"{PIPELINE}: generated narration is too short")
print(json.dumps({
    "pipeline": PIPELINE,
    "delivery_profile": profile["name"],
    "configured_playback_speed": float(profile["speed"]),
    "configured_pause_scale": float(profile["pause_scale"]),
    "audio": str(audio),
    "bytes": audio.stat().st_size,
    "actual_engine": report["actual_engine"],
    "phrase_languages": report.get("chatterbox_phrase_languages"),
    "speech_seconds": report.get("speech_seconds"),
    "words_per_minute": report.get("speech_words_per_minute"),
    "human_voice_review": "pending; listen to the attached WAV",
}, ensure_ascii=False, indent=2))
