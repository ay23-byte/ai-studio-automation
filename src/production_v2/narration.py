"""Free narration adapters with an explicit, labelled offline mock backend."""
from __future__ import annotations

import asyncio
import importlib.util
import math
import re
import shutil
import struct
import wave
from pathlib import Path
from typing import Protocol

from .config import V2Config
from .errors import ProviderError
from .models import NarrationSegment, Script


DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def apply_pronunciation(text: str, mapping: dict[str, str]) -> str:
    for word, replacement in sorted(mapping.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(rf"\b{re.escape(word)}\b", str(replacement), text, flags=re.I)
    return text


def voice_for(text: str, config: V2Config) -> str:
    """Pick the voice for the actual script language (§8.1).

    Devanagari narration always gets the Hindi voice (an English voice would
    garble it); Hindi runs without Devanagari also select the Hindi voice,
    while Hinglish (Roman) keeps the Indian-English voice.
    """
    if DEVANAGARI.search(text) or config.language == "hindi":
        return config.hindi_voice
    return config.tts_voice


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def _decode_to_wav_16k(source: Path, config: V2Config) -> Path:
    """Normalize narration audio to the mixer's 16 kHz mono PCM timeline.

    espeak-ng writes 22.05 kHz WAVs and edge-tts writes MP3, while
    ``concat_segments`` requires 16 kHz mono PCM — every real backend
    decodes through FFmpeg so actual decoded duration drives timing (8.1).
    """
    source = Path(source)
    if source.suffix.lower() == ".wav":
        try:
            with wave.open(str(source), "rb") as handle:
                if handle.getframerate() == 16_000 and handle.getnchannels() == 1:
                    return source
        except (wave.Error, OSError):
            pass
    from .ffmpeg_io import resolve_ffmpeg, run
    ffmpeg = resolve_ffmpeg(config)
    if not ffmpeg:
        raise ProviderError("FFmpeg is required to normalize narration audio")
    target = source.with_name(source.stem + "_16k.wav")
    run([ffmpeg, "-y", "-hide_banner", "-loglevel", "warning",
         "-i", str(source), "-ar", "16000", "-ac", "1",
         "-c:a", "pcm_s16le", str(target)],
        timeout=config.ffmpeg_timeout_seconds)
    if not target.is_file() or target.stat().st_size <= 44:
        raise ProviderError(f"narration decode produced no audio: {source.name}")
    return target


def retime_scenes_from_segments(script: Script,
                                segments: list[NarrationSegment]) -> float:
    """Align scene timing to actual narration (8.2).

    Each scene slot becomes ``max(planned, actual speech + 0.2 s breath)`` so
    slow speech is never clipped while short narration keeps its breathing
    room. Segment timestamps are re-anchored to the scene slots, keeping
    audio, video and subtitles on one timeline. Returns the new total.
    """
    actual_by_id = {
        segment.id: max(0.05, float(segment.end) - float(segment.start))
        for segment in segments
    }
    cursor = 0.0
    for scene in script.scenes:
        actual = actual_by_id.get(scene.id)
        if actual is not None:
            scene.visual.duration = round(
                max(float(scene.visual.duration), actual + 0.2), 3)
        scene.start = round(cursor, 3)
        scene.end = round(cursor + float(scene.visual.duration), 3)
        cursor = scene.end
    scenes_by_id = {scene.id: scene for scene in script.scenes}
    for segment in segments:
        scene = scenes_by_id.get(segment.id)
        if scene is None:
            continue
        segment.start = float(scene.start)
        segment.end = round(segment.start + actual_by_id[segment.id], 3)
    return round(cursor, 3)


class Narrator(Protocol):
    backend: str

    def synthesize(self, script: Script, output_dir: Path, config: V2Config) -> list[NarrationSegment]: ...


class MockNarrator:
    """Deterministic tone narration for offline pipeline tests, never for publication."""

    backend = "mock_offline_tone"

    def synthesize(self, script: Script, output_dir: Path, config: V2Config) -> list[NarrationSegment]:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        segments: list[NarrationSegment] = []
        cursor = 0.0
        for index, scene in enumerate(script.scenes, start=1):
            text = apply_pronunciation(scene.narration, config.pronunciation_map)
            words = max(1, len(text.split()))
            duration = min(6.0, max(1.2, words * 0.32))
            path = output_dir / f"narration_{index:02d}.wav"
            _write_tone(path, duration, 220 + (index % 5) * 40)
            segments.append(NarrationSegment(
                id=scene.id, text=text, start=round(cursor, 3),
                end=round(cursor + duration, 3), audio_path=str(path), voice=self.backend))
            cursor += duration
        return segments


def _write_tone(path: Path, duration: float, frequency: float) -> None:
    rate = 16_000
    frames = int(rate * duration)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        for i in range(frames):
            envelope = min(1.0, i / (rate * 0.05), (frames - i) / (rate * 0.05))
            sample = int(9000 * envelope * math.sin(2 * math.pi * frequency * i / rate))
            handle.writeframes(struct.pack("<h", sample))


class EspeakNarrator:
    backend = "espeak-ng-free-fallback"

    def synthesize(self, script: Script, output_dir: Path, config: V2Config) -> list[NarrationSegment]:
        binary = shutil.which("espeak-ng") or shutil.which("espeak")
        if not binary:
            raise ProviderError("neither espeak-ng nor espeak is installed")
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        segments: list[NarrationSegment] = []
        cursor = 0.0
        for index, scene in enumerate(script.scenes, start=1):
            text = apply_pronunciation(scene.narration, config.pronunciation_map)
            path = output_dir / f"narration_{index:02d}.wav"
            import subprocess
            command = [binary, "-w", str(path), "-s", "165"]
            if DEVANAGARI.search(text):
                command += ["-v", "hi"]
            result = subprocess.run([*command, text],
                                    capture_output=True, text=True, timeout=60)
            if result.returncode and command[-2:-1] == ["-v"]:
                # This espeak build has no Hindi voice; retry with the default
                # voice rather than failing the run (flagged by the QA gate).
                result = subprocess.run([binary, "-w", str(path), "-s", "165", text],
                                        capture_output=True, text=True, timeout=60)
            if result.returncode or not path.is_file():
                raise ProviderError(f"espeak failed for {scene.id}: {result.stderr[:300]}")
            path = _decode_to_wav_16k(path, config)
            duration = _wav_duration(path)
            segments.append(NarrationSegment(id=scene.id, text=text, start=round(cursor, 3),
                                             end=round(cursor + duration, 3),
                                             audio_path=str(path), voice=self.backend))
            cursor += duration
        return segments


class EdgeFreeNarrator:
    """Unpaid, unofficial Edge TTS adapter; falls back through the selector."""

    backend = "edge-tts-free"

    def synthesize(self, script: Script, output_dir: Path, config: V2Config) -> list[NarrationSegment]:
        if importlib.util.find_spec("edge_tts") is None:
            raise ProviderError("edge_tts is not installed")
        import edge_tts
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        segments: list[NarrationSegment] = []
        cursor = 0.0

        async def run() -> None:
            nonlocal cursor
            for index, scene in enumerate(script.scenes, start=1):
                text = apply_pronunciation(scene.narration, config.pronunciation_map)
                path = output_dir / f"narration_{index:02d}.mp3"
                await edge_tts.Communicate(text, voice_for(text, config)).save(str(path))
                # Actual decoded duration drives segment timing — never the
                # script's planned scene length (8.1/8.2).
                wav = _decode_to_wav_16k(path, config)
                duration = _wav_duration(wav)
                segments.append(NarrationSegment(id=scene.id, text=text, start=round(cursor, 3),
                                                 end=round(cursor + duration, 3),
                                                 audio_path=str(wav), voice=self.backend))
                cursor += duration

        try:
            asyncio.run(run())
        except Exception as exc:  # noqa: BLE001 - provider instability must be recoverable
            raise ProviderError(f"Edge TTS failed: {str(exc)[:300]}") from exc
        return segments


def select_narrator(config: V2Config) -> tuple[Narrator, list[str]]:
    """Choose a free backend. Never select a paid service."""
    warnings: list[str] = []
    if config.provider == "mock":
        return MockNarrator(), ["mock narration is for offline tests, not publication"]
    if importlib.util.find_spec("edge_tts") is not None:
        return EdgeFreeNarrator(), ["selected edge-tts (free, unofficial); verify voice quality before release"]
    if shutil.which("espeak-ng") or shutil.which("espeak"):
        return EspeakNarrator(), ["selected espeak-ng (free, accessibility quality); review before release"]
    warnings.append("no free speech backend available; using labelled offline mock")
    return MockNarrator(), warnings
