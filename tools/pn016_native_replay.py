"""Unprompted decoding of generated native-voice controls; no matrix verdict."""
import hashlib
import json
import re
import sys
from pathlib import Path
from tools.narration_hindi_qualification import CONTROLS
from src.narration_phrase_qa import score
from tools.narration_duration_acceptance import provision_primary_asr

HOLDOUT=("इस तरह हर प्रश्न का जवाब दे सके।","इस तरह हर प्रश्न का जवाब दे सकें।",
         "फिर समय पर लौट आए।","फिर समय पर लौट आएँ।")
REGRESSION=(
 "गति का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।",
 "ऊष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।",
 "light को समझने के लिए पहले ध्यान से निरीक्षण करें और अपने अनुभव को स्पष्ट शब्दों में लिखें।",
 "air के पाठ में एक सरल चित्र शब्दों को अवलोकन से जोड़ने में हमारी सहायता कर सकता है।",
 "A useful question about sound helps us distinguish an observation from a possible explanation.",
 "कल्पना करें कि आप किसी छोटे विद्यार्थी को ऊर्जा समझा रहे हैं और उसकी सहायता के लिए एक उपयोगी उदाहरण चुनिए।",
 "एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना आप तारे का वर्णन कैसे करेंगे।")
def lang(text):
    return "english" if not re.search(r'[\u0900-\u097f]',text) else "hinglish" if re.search(r'[A-Za-z]',text) else "hindi"
TEXTS=CONTROLS+HOLDOUT+REGRESSION
def main():
    if sys.argv[1]=="prompts":
        Path(sys.argv[2]).write_text(json.dumps([{"text":t,"language":lang(t)} for t in TEXTS],ensure_ascii=False))
        return
    from faster_whisper import WhisperModel
    from huggingface_hub import snapshot_download
    model_name=sys.argv[2]
    root=Path("native-evidence")
    root.mkdir(exist_ok=True)
    result={"scope":"fixed_native_voice_diagnostic_no_matrix_pass","provider":"Oomni/mithi-v2-flash@1fc0dd68496a2483508ec764d310146c41ff90be","recognizer":model_name,"rows":[]}
    def save():
        (root/f"{model_name}.json").write_text(json.dumps(result,ensure_ascii=False,indent=2))
    model=WhisperModel(provision_primary_asr("hindi" if model_name=="vaani" else "hinglish",Path("native-model"),snapshot_download),device="cpu",compute_type="int8",cpu_threads=4,local_files_only=True)
    for voice in ("satvik","charvi"):
        group={"voice":voice,"rows":[]}
        result["rows"].append(group)
        for i,t in enumerate(TEXTS):
            path=Path("native-wavs")/voice/f"{i:02d}.wav"
            before=hashlib.sha256(path.read_bytes()).hexdigest()
            segments,_=model.transcribe(str(path),language="en" if lang(t)=="english" else "hi",condition_on_previous_text=False,beam_size=5)
            observed=" ".join(s.text for s in segments)
            if before!=hashlib.sha256(path.read_bytes()).hexdigest(): raise ValueError("Audio changed")
            row=score(t,observed,language=lang(t))
            row["sha256"]=before
            if i<8: row["opposite_status"]=score(TEXTS[i^1],observed,language="hindi")["status"]
            group["rows"].append(row)
            print(voice,i,row["status"],observed,flush=True)
            save()
        group["controls_passed"]=all(r["status"]=="PASS" and r["opposite_status"]=="REVIEW" for r in group["rows"][:8])
        group["full_passed"]=group["controls_passed"] and all(r["status"]=="PASS" for r in group["rows"][8:])
        save()
if __name__=="__main__": main()
