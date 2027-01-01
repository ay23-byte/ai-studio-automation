"""Review-only V3 runner using the existing configured LLM provider chain."""
import argparse
import json
from pathlib import Path

from core.ffmpeg_utils import probe_streams
from core.llm import complete_with_fallbacks
from src.code_video_planner import generate_scenes
from src.code_video_sequence import assemble

def build(narration_text, narration_audio, output, cache, *, vertical=False, complete=None, scientific=False, svg=False, routed=False, timed_scenes=None, crossfade_frames=0):
    info = probe_streams(narration_audio)
    if not info["has_audio"]:
        raise ValueError("Narration audio required")
    if complete is None:
        def complete(prompt):
            # Array output is required; some providers' JSON object mode rejects arrays.
            return complete_with_fallbacks(prompt, json_mode=False)
    scene_words = None
    if timed_scenes is None:
        scenes = generate_scenes(narration_text, info["duration_seconds"], complete)
        cues = None
    else:
        from src.code_video_timing import plan_cues
        if not isinstance(timed_scenes, dict):
            raise ValueError("Invalid timed scene input")
        if set(timed_scenes) == {"scenes", "cues"}:
            scenes, cues = timed_scenes["scenes"], timed_scenes["cues"]
        elif set(timed_scenes) == {"scenes", "words", "scene_word_counts"}:
            from src.code_video_word_cues import word_cues
            scenes = timed_scenes["scenes"]
            cues = word_cues(scenes, info["duration_seconds"], timed_scenes["words"], timed_scenes["scene_word_counts"])
        elif set(timed_scenes) == {"scenes", "timing_bundle", "scene_word_counts"}:
            from src.code_video_word_integration import read_bundle, localize_words
            scenes = timed_scenes["scenes"]
            words = read_bundle(timed_scenes["timing_bundle"], narration_audio, info["duration_seconds"])
            from src.code_video_sync_qa import tokens
            if tokens(narration_text) != tokens(" ".join(row["text"] for row in words)):
                raise ValueError("Timing bundle words do not match intended narration")
            cues, scene_words = localize_words(scenes, info["duration_seconds"], words, timed_scenes["scene_word_counts"])
        else:
            raise ValueError("Timed scenes require cues, observed words or an audio-bound timing bundle")
        plan_cues(scenes, info["duration_seconds"], cues)
    options = {"scientific": True} if scientific else {}
    if svg:
        options["svg"] = True
    if routed:
        options['routed'] = True
    if cues is not None:
        options["cues"] = cues
    if scene_words is not None:
        options["scene_words"] = scene_words
    if crossfade_frames:
        options["crossfade_frames"] = crossfade_frames
    return assemble(scenes, narration_audio, output, cache, vertical=vertical, **options)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--script", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--vertical", action="store_true")
    parser.add_argument("--scientific", action="store_true", help="Enable strict scientific catalogue routing")
    parser.add_argument("--svg", action="store_true", help="Render charts and timelines with CairoSVG")
    parser.add_argument('--routed', action='store_true', help='Enable parameterized animation routing')
    parser.add_argument("--timed-scenes", type=Path, help="Validated scene/cue JSON from an external narration alignment step")
    parser.add_argument("--crossfade-frames", type=int, choices=range(13), default=0, help="Picture-only crossfade; incompatible with timed word panels")
    args = parser.parse_args()
    if args.script.stat().st_size > 400000:
        parser.error("Script exceeds input size limit")
    timed_scenes = None
    if args.timed_scenes is not None:
        if args.timed_scenes.stat().st_size > 2000000:
            parser.error("Timed scene input exceeds size limit")
        timed_scenes = json.loads(args.timed_scenes.read_text(encoding="utf-8"))
        if not isinstance(timed_scenes, dict):
            parser.error("Timed scene input must be an object")
    build(args.script.read_text(encoding="utf-8"), args.audio, args.output,
          args.cache, vertical=args.vertical, scientific=args.scientific, svg=args.svg, routed=args.routed, timed_scenes=timed_scenes, crossfade_frames=args.crossfade_frames)

if __name__ == "__main__":
    main()
