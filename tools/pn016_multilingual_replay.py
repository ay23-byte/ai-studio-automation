"""Replay archived real audio and test fixed bilingual candidates; no acceptance override."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from tools.narration_hindi_qualification import CONTROLS
from src.narration_phrase_qa import score

MODELS = {
    "0.6B": "5eb144179a02acc5e5ba31e748d22b0cf3e303b0",
    "1.7B": "7278e1e70fe206f11671096ffdd38061171dd6e5",
}
HOLDOUT = (
    "इस तरह हर प्रश्न का जवाब दे सके।",
    "इस तरह हर प्रश्न का जवाब दे सकें।",
    "फिर समय पर लौट आए।",
    "फिर समय पर लौट आएँ।",
)
REGRESSION = (
    "गति का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।",
    "ऊष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।",
    "light को समझने के लिए पहले ध्यान से निरीक्षण करें और अपने अनुभव को स्पष्ट शब्दों में लिखें।",
    "air के पाठ में एक सरल चित्र शब्दों को अवलोकन से जोड़ने में हमारी सहायता कर सकता है।",
    "A useful question about sound helps us distinguish an observation from a possible explanation.",
    "कल्पना करें कि आप किसी छोटे विद्यार्थी को ऊर्जा समझा रहे हैं और उसकी सहायता के लिए एक उपयोगी उदाहरण चुनिए।",
    "एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना आप तारे का वर्णन कैसे करेंगे।",
)
# Names fixed before transcription; only synthesize advertised voices.
CANDIDATES = ("hi-IN-MadhurNeural", "hi-IN-SwaraNeural", "hi-IN-AaravNeural",
              "en-US-AndrewMultilingualNeural", "en-US-EmmaMultilingualNeural")

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def lang(text):
    if not re.search(r"[\u0900-\u097f]", text):
        return "english"
    return "hinglish" if re.search(r"[A-Za-z]", text) else "hindi"

async def edge_generate(text, voice, path):
    import edge_tts
    mp3 = path.with_suffix(".mp3")
    try:
        await edge_tts.Communicate(text, voice, rate="-5%", pitch="+0Hz").save(str(mp3))
        subprocess.run(["ffmpeg","-v","error","-y","-i",str(mp3),"-ar","16000","-ac","1",str(path)],check=True)
    finally:
        mp3.unlink(missing_ok=True)

def main():
    import torch
    import edge_tts
    from qwen_asr import Qwen3ASRModel
    from huggingface_hub import snapshot_download
    size = os.environ["PROBE_MODEL"]
    repo = "Qwen/Qwen3-ASR-" + size
    root = Path("qwen-evidence")
    root.mkdir()
    report = {"scope":"diagnostic_only_no_matrix_pass", "model":repo+"@"+MODELS[size],
              "decode_policy":"natural_language_autodetection_without_transcript_context",
              "archived_hindi":[], "archived_hinglish":[], "fresh":[], "errors":[]}
    def persist():
        (root/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    try:
        torch.set_num_threads(min(4,os.cpu_count() or 1))
        torch.set_num_interop_threads(1)
        local = snapshot_download(repo,revision=MODELS[size],allow_patterns=["*.json","*.safetensors","merges.txt"])
        model = Qwen3ASRModel.from_pretrained(local,dtype=torch.bfloat16,device_map="cpu",
                  max_inference_batch_size=1,max_new_tokens=192,attn_implementation="eager")
        def evaluate(text, path, opposite=None):
            before = digest(path)
            # ASR sees only audio; no expected words or context anywhere.
            result = model.transcribe(audio=str(path),language=None)[0]
            if digest(path)!=before:
                raise ValueError("Audio changed during recognition")
            row=score(text,result.text,language=lang(text))
            row.update(audio_sha256=before,detected_language=result.language)
            if opposite:
                row["opposite_status"]=score(opposite,result.text,language=lang(text))["status"]
            print(f"{path.name}: {row['status']} {result.text}",flush=True)
            return row
        for directory in sorted(Path("hindi-archive/hindi-qualification").iterdir()):
            if not directory.is_dir(): continue
            group={"voice":directory.name,"rows":[]}
            report["archived_hindi"].append(group)
            for i, text in enumerate(CONTROLS):
                group["rows"].append(evaluate(text,directory/f"{i}.wav",CONTROLS[i^1]))
            group["qualified"]=all(r["status"]=="PASS" and r["opposite_status"]=="REVIEW" for r in group["rows"])
            persist()
        history = next(Path("hinglish-archive/evidence").glob("narration-qa-*/repair/repair_report.json"))
        data=json.loads(history.read_text())
        for rejected in data["rejected_audio"]:
            i=rejected["phrase_index"]
            expected = data["history"][i]["attempts"][0]["qa"]["phrases"][0]["expected_transcript"]
            row=evaluate(expected,history.parent/rejected["audio"])
            row["phrase_index"]=i
            report["archived_hinglish"].append(row)
            persist()
        # The native Hindi and bilingual stock voices may or may not be
        # available through the exact existing provider, not assumed from docs.
        listed={v["ShortName"] for v in asyncio.run(edge_tts.list_voices())}
        report["available_candidates"]=[v for v in CANDIDATES if v in listed]
        for voice in report["available_candidates"]:
            directory=root/voice
            directory.mkdir()
            group={"voice":voice,"rows":[]}
            report["fresh"].append(group)
            texts=CONTROLS+HOLDOUT+REGRESSION
            for i,text in enumerate(texts):
                path=directory/f"{i:02d}.wav"
                try:
                    asyncio.run(edge_generate(text,voice,path))
                    group["rows"].append(evaluate(text,path,texts[i^1] if i<8 else None))
                except Exception as exc:
                    group["error"]=f"{type(exc).__name__}: {exc}"[:500]
                    break
                persist()
            group["controls_qualified"]=(len(group["rows"])>=8 and all(
                r["status"]=="PASS" and r["opposite_status"]=="REVIEW" for r in group["rows"][:8]))
            group["full_regression_qualified"]=(group["controls_qualified"] and len(group["rows"])==len(texts) and
                all(r["status"]=="PASS" for r in group["rows"][8:]))
            persist()
    except Exception as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}"[:1000])
        raise
    finally:
        persist()

if __name__=="__main__":
    main()
