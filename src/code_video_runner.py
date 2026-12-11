"""Review-only V3 runner using the existing configured LLM provider chain."""
import argparse
from pathlib import Path

from core.ffmpeg_utils import probe_streams
from core.llm import complete_with_fallbacks
from src.code_video_planner import generate_scenes
from src.code_video_sequence import assemble

def build(narration_text, narration_audio, output, cache, *, vertical=False, complete=None, scientific=False, svg=False, routed=False):
    info = probe_streams(narration_audio)
    if not info["has_audio"]:
        raise ValueError("Narration audio required")
    if complete is None:
        def complete(prompt):
            # Array output is required; some providers' JSON object mode rejects arrays.
            return complete_with_fallbacks(prompt, json_mode=False)
    scenes = generate_scenes(narration_text, info["duration_seconds"], complete)
    options = {"scientific": True} if scientific else {}
    if svg:
        options["svg"] = True
    if routed:
        options['routed'] = True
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
    args = parser.parse_args()
    if args.script.stat().st_size > 400000:
        parser.error("Script exceeds input size limit")
    build(args.script.read_text(encoding="utf-8"), args.audio, args.output,
          args.cache, vertical=args.vertical, scientific=args.scientific, svg=args.svg, routed=args.routed)

if __name__ == "__main__":
    main()
