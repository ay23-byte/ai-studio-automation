"""Non-publishing production speech → animation → editor integration check.

The news case is a bilingual graphics fixture, never a current news claim.
Only controlled text and a generated reference are allowed here.
"""
import json
import os
from pathlib import Path

from core import editor_longform, editor_shorts, pipeline
from core.animation_integration import render_animation
from core.ffmpeg_utils import probe_streams
from core.jobs import Checkpoint
from core.subtitles_export import clamp_to_narration, write_sidecars

CASES = {
    "english": ("general_shorts", "physics_short", "1.00",
                "A sine wave rises and falls in a smooth pattern. "
                "Watch how the curve returns to the same height after 84 complete cycles, "
                "with a 12% height variation. The STS payload launched on schedule."),
    "hinglish": ("daily_news", "news_short", "1.00",
                 "आज हम एक तरंग का आकार देखेंगे। A sine wave rises and falls in a smooth pattern. "
                 "ध्यान से देखिए कि यह आकार कैसे दोहराया जाता है।"),
    "hindi": ("longform_documentary", "documentary", "0.90",
              "साइन तरंग का आकार ध्यान से देखिए। यह रेखा पहले ऊपर जाती है और फिर नीचे आती है। "
              "हर चक्र के बाद यही आकार फिर दिखाई देता है।"),
}



def _stage(name, fn):
    """Run one smoke stage; on failure emit a retrievable CI annotation."""
    try:
        return fn()
    except Exception as exc:
        detail = " ".join(f"{type(exc).__name__}: {exc}".split())[:600]
        print(f"::error title=Smoke stage failed::{name}: {detail}", flush=True)
        raise


def main():
    # Reproduce the initial model state without reseeding individual repairs.
    import random
    import numpy as np
    import torch
    random.seed(42)
    np.random.seed(42)
    torch.manual_seed(42)
    lang = os.environ["STUDIO_SMOKE_LANGUAGE"]
    profile, kind, speed, text = CASES[lang]
    doc = kind == "documentary"
    if os.getenv("CHATTERBOX_REFERENCE_AUDIO_PATH"):
        raise ValueError("Integration test cannot use private voice material")
    # CI-002: use the qualified engine per language, exactly like production
    # builds (English=Chatterbox; Hindi/Hinglish=qualified Edge Madhur).
    engine = "chatterbox" if lang == "english" else "edge"
    os.environ.update(TTS_ENGINE=engine, TTS_REQUIRE_ENGINE=engine,
                      TTS_VOICE="" if engine == "chatterbox" else "hi-IN-MadhurNeural",
                      TTS_DELIVERY_PROFILE=profile, CHATTERBOX_PLAYBACK_SPEED=speed,
                      STUDIO_PRODUCTION_NARRATION="verified-v1", PV2_ANIMATION_MODE="auto_strict",
                      NVIDIA_TTS_ENABLED="0", PV2_UPLOAD="0",
                      # Live exercise of the curated acronym letter-spelling
                      # policy (run 51581237334: STS decoded as 'stets'): the
                      # English fixture now contains STS, the qualified engine
                      # speaks it letter-by-letter, and the independent phrase
                      # QA folds the decoded single-letter run back onto STS.
                      TTS_ACRONYM_LETTER_SPELLING="1")
    root = Path("speech-check").resolve()
    root.mkdir(exist_ok=False)
    checkpoint = Checkpoint("integration", root, mirror_to_db=False)
    voice, timings = _stage(
        "voice", lambda: pipeline._voice_stage(checkpoint, text, root, lang, "male"))

    def _resume():
        resumed = Checkpoint("integration", root, mirror_to_db=False)
        if pipeline._voice_stage(resumed, text, root, lang, "male") != (voice, timings):
            raise RuntimeError("Resumed speech differs from the original")

    _stage("voice-resume", _resume)
    duration = probe_streams(voice)["duration_seconds"]
    tail = 1.5 if doc else pipeline.TAIL
    fade = editor_longform.FADE if doc else editor_shorts.FADE
    clip = _stage("animation", lambda: render_animation(
        narration=text, visual_type="diagram", visual_prompt="",
        scene_id="wave", output_dir=root, content_type=kind,
        duration_seconds=duration + tail + fade))
    if not clip or clip["automated_qa"] != "PASS":
        raise RuntimeError("Expected a checked scientific animation")
    timings = clamp_to_narration(timings, duration)
    sidecars = write_sidecars(timings, root)
    ass = root / "captions.ass"
    out = root / "render.mp4"
    def _render():
        if doc:
            sections = [dict(title="Wave", _media=clip, _dur=duration + tail, _start=0, narration=text)]
            pipeline._make_ass_longform(timings, sections, duration, ass, False)
            editor_longform.render(sections, voice, ass, duration, out)
        else:
            pipeline._make_ass_shorts(timings, "", "", duration, [], ass, False)
            editor_shorts.render([clip], [duration + tail], [], voice, ass, duration, out)
        return probe_streams(out)

    media = _stage("render", _render)
    expected = (1920, 1080) if doc else (1080, 1920)
    if (not media["has_audio"] or not media["has_video"] or sidecars["cue_count"] < 1
            or (media["width"], media["height"]) != expected
            or abs(media["duration_seconds"] - duration - tail) > .1):
        raise RuntimeError(f"Incomplete {kind} integration render: {media}")
    evidence = dict(profile=profile, language=lang, narration_seconds=duration,
                    media=media, cues=sidecars["cue_count"], production_certified=False)
    (root / "technical.json").write_text(json.dumps(evidence, indent=2))
    print(json.dumps(evidence))


if __name__ == "__main__":
    main()
