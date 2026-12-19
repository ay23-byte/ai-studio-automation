"""Non-publishing real model smoke test using the checkpoint default narrator."""
import hashlib
import json
import os
from pathlib import Path
import time

SCRIPTS = {
    "english": "Light travels through space. We observe the stars and learn about the universe.",
    "hindi": "प्रकाश अंतरिक्ष में यात्रा करता है। हम तारों को देखकर ब्रह्मांड के बारे में सीखते हैं।",
    "hinglish": "आज हम प्रकाश के बारे में जानेंगे। Light travels through space.",
}


def main():
    root = Path("live-smoke-results")
    root.mkdir(exist_ok=False)
    summary = {"scope": "live_short_smoke_not_full_acceptance", "cases": {},
               "production_certified": False, "video_sync_verified": False}
    try:
        from huggingface_hub import snapshot_download
        from core.voice import _synth_chatterbox, _chatterbox_spoken_text, _chatterbox_language_id, _speech_chunks
        from src.narration_phrase_qa import inspect_phrases
        from src.narration_speaker_qa import inspect_audio, digest
        from src.narration_mastering import master
        from core.ffmpeg_utils import probe_streams, run, ffmpeg_bin
        whisper = snapshot_download("Systran/faster-whisper-small")
        speaker = snapshot_download("speechbrain/spkrec-ecapa-voxceleb")
        # Use a separate generated default-checkpoint anchor, never a person's recording.
        reference = root / "default-anchor.wav"
        _synth_chatterbox("The natural world offers many opportunities to learn. We can observe carefully and ask thoughtful questions about the evidence.", "english", reference)
        reference_hash = digest(reference)
        for language, script in SCRIPTS.items():
            started = time.monotonic()
            folder = root / language
            folder.mkdir()
            result = {"status": "REVIEW"}
            try:
                phrases = []
                for index, sentence in enumerate(_speech_chunks(script, language=language)):
                    wav = folder / f"phrase-{index}.wav"
                    _synth_chatterbox(sentence, language, wav)
                    phrases.append({"audio": str(wav), "expected": _chatterbox_spoken_text(
                        sentence, _chatterbox_language_id(sentence, language))})
                lexical = inspect_phrases(phrases, whisper, language)
                result["lexical"] = lexical
                joined = folder / "voice.wav"
                args = [ffmpeg_bin(), "-y"]
                for phrase in phrases:
                    args += ["-i", phrase["audio"]]
                graph = ";".join(f"[{i}:a]aresample=48000,aformat=channel_layouts=mono[a{i}]" for i in range(len(phrases)))
                graph += ";" + "".join(f"[a{i}]" for i in range(len(phrases))) + f"concat=n={len(phrases)}:v=0:a=1[out]"
                run(args + ["-filter_complex", graph, "-map", "[out]", "-c:a", "pcm_s16le", str(joined)], timeout=120)
                duration = probe_streams(joined)["duration_seconds"]
                result["duration_seconds"] = duration
                result["audio_sha256"] = digest(joined)
                try:
                    result["speaker"] = inspect_audio(joined, reference, reference_hash,
                        [{"chapter": "smoke", "start": 0, "end": duration}], speaker)
                except Exception as exc:
                    result["speaker"] = {"status": "REVIEW", "error": str(exc)[:500]}
                result["mastering"] = master(joined, folder / "master")
                if (lexical["status"] == "PASS" and result["speaker"]["status"] == "MATCH"
                        and result["mastering"]["status"] == "TECHNICAL_PASS"):
                    result["status"] = "SMOKE_PASS"
            except Exception as exc:
                result["error"] = str(exc)[:500]
                result["error_type"] = type(exc).__name__
            result["elapsed_seconds"] = round(time.monotonic() - started, 2)
            summary["cases"][language] = result
            (folder / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        summary["provisioning_error"] = str(exc)[:500]
    finally:
        summary["passed"] = sum(r["status"] == "SMOKE_PASS" for r in summary["cases"].values())
        (root / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if summary["passed"] != len(SCRIPTS):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
