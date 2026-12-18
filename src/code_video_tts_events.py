"""Opt-in narration and observed timing capture from the same Edge TTS stream."""
import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path
import tempfile

from core.ffmpeg_utils import probe_streams
from src.code_video_word_cues import edge_word_events


async def capture(text, voice, destination, *, communicate=None, probe=probe_streams):
    """Create a new audio/timing bundle; never overwrite an existing bundle."""
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 100000:
        raise ValueError("Invalid narration text")
    if not isinstance(voice, str) or not 1 <= len(voice) <= 100:
        raise ValueError("Invalid voice")
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if communicate is None:
        import edge_tts
        communicate = edge_tts.Communicate
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        bundle = Path(tmp) / "bundle"
        bundle.mkdir()
        audio = bundle / "narration.mp3"
        events = []
        total_bytes = 0
        async def collect():
            nonlocal total_bytes
            with audio.open("wb") as out:
                async for event in communicate(text, voice, boundary="WordBoundary").stream():
                    if event.get("type") == "audio":
                        data = event["data"]
                        total_bytes += len(data)
                        if total_bytes > 100 * 1024 * 1024:
                            raise ValueError("Audio size limit exceeded")
                        out.write(data)
                    elif event.get("type") == "WordBoundary":
                        events.append(event)
                        if len(events) > 100000:
                            raise ValueError("Word event limit exceeded")
        await asyncio.wait_for(collect(), timeout=1800)
        if not total_bytes:
            raise ValueError("No narration audio received")
        words = edge_word_events(events)
        info = probe(audio)
        duration = info["duration_seconds"]
        if not info["has_audio"] or not math.isfinite(duration) or not 1 <= duration <= 1800:
            raise ValueError("Invalid narration media")
        # Reuse the strict word validation via one scene per short grouping
        # only at the subsequent scene alignment step; here validate the
        # captured word sequence independently of scene duration limits.
        last = 0.0
        for word in words:
            if not last <= word["start"] < word["end"] <= duration:
                raise ValueError("Invalid observed speech timing")
            if not isinstance(word["text"], str) or not word["text"].strip() or len(word["text"]) > 200:
                raise ValueError("Invalid observed word text")
            last = word["end"]
        digest = hashlib.sha256(audio.read_bytes()).hexdigest()
        report = {"schema": 1, "source": "edge_tts_word_boundary", "voice": voice,
                  "duration_seconds": duration, "audio_sha256": digest,
                  "word_count": len(words), "status": "PASS"}
        (bundle / "word_timestamps.json").write_text(json.dumps(words, ensure_ascii=False, indent=2), encoding="utf-8")
        (bundle / "timing_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        if destination.exists():
            raise FileExistsError(destination)
        bundle.rename(destination)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--script", type=Path, required=True)
    parser.add_argument("--voice", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.script.stat().st_size > 400000:
        parser.error("Narration input exceeds size limit")
    asyncio.run(capture(args.script.read_text(encoding="utf-8"), args.voice, args.output_dir))


if __name__ == "__main__":
    main()
