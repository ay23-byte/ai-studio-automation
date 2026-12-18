"""Opt-in local Whisper and Tesseract inspection of a completed motion video.

Model files and OCR language packs must already be installed locally.
No cloud recognition, model download, or publishing is performed.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from core.ffmpeg_utils import ffmpeg_bin, probe_streams
from src.code_video_sync_qa import compare
from src.code_video_word_integration import read_bundle


def inspect(video, audio, bundle, model_path, language):
    from faster_whisper import WhisperModel
    video, audio, model_path = map(Path, (video, audio, model_path))
    if not model_path.is_dir():
        raise ValueError("Local Whisper model directory required")
    duration = probe_streams(audio)["duration_seconds"]
    reference = read_bundle(bundle, audio, duration)
    info = probe_streams(video)
    if not info["has_audio"] or not info["has_video"] or abs(info["duration_seconds"]-duration) > .12:
        raise ValueError("Final media does not match narration duration")
    if not 1 <= len(reference) <= 1500:
        raise ValueError("Inspect at most 1500 word records per run")
    model = WhisperModel(str(model_path.resolve()), device="cpu", compute_type="int8", local_files_only=True)
    recognized = []
    segments, _ = model.transcribe(str(video), word_timestamps=True,
                                  language={"english":"en","hindi":"hi","hinglish":None}[language],
                                  condition_on_previous_text=False)
    for segment in segments:
        for word in segment.words or []:
            recognized.append({"start":word.start,"end":word.end,"text":word.word})
            if len(recognized)>1500:
                raise ValueError("Recognition budget exceeded")
    visual = []
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp)/"frame.png"
        for word in reference:
            frame = (round(word["start"]*24)+round(word["end"]*24))//2
            timestamp = frame/24
            subprocess.run([ffmpeg_bin(),"-nostdin","-v","error","-y","-ss",str(timestamp),
                            "-i",str(video),"-frames:v","1",str(image)],check=True,timeout=30)
            result = subprocess.check_output(["tesseract",str(image),"stdout","-l",
                      {"english":"eng","hindi":"hin","hinglish":"eng+hin"}[language],"--psm","11"],
                      timeout=30,text=True,encoding="utf-8")
            visual.append({"timestamp":timestamp,"text":result})
            image.unlink()
    report = compare(reference,recognized,visual,language=language)
    report["speech_engine"]="local_faster_whisper"
    report["visual_engine"]="tesseract_full_frame"
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("video","audio","bundle","model","report"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--language",choices=["english","hindi","hinglish"],required=True)
    a=p.parse_args()
    report=inspect(a.video,a.audio,a.bundle,a.model,a.language)
    a.report.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    if report["status"]!="PASS":
        raise SystemExit(2)


if __name__=="__main__":
    main()
