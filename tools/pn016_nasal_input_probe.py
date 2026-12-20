"""Real Hindi fixed pronunciation and decoder qualification diagnostic.
A candidate must pass all 8 positive AND opposite-form controls before
program text. No transcript prompt, expected-dependent decoder, or pass override.
"""
import asyncio
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import unicodedata
import torch
from huggingface_hub import snapshot_download
from qwen_asr import Qwen3ASRModel
from core.voice import _synth_edge, _to_wav, _prosody
from tools.narration_duration_acceptance import corpus_sentences
from tools.narration_hindi_qualification import CONTROLS
from src.narration_phrase_qa import score

HOLDOUT=("इस तरह हर प्रश्न का जवाब दे सके।","इस तरह हर प्रश्न का जवाब दे सकें।",
         "फिर समय पर लौट आए।","फिर समय पर लौट आएँ।")
TEXTS=CONTROLS+HOLDOUT
MODEL="Qwen/Qwen3-ASR-1.7B"
REVISION="7278e1e70fe206f11671096ffdd38061171dd6e5"
POLICIES={
 "nasal-mark":{"जाएँ":"जाएं","आएँ":"आएं"},
 "glide-nasal":{"जाएँ":"जायें","आएँ":"आयें"},
}

def input_text(text, policy):
    mapping=POLICIES[policy]
    def is_word(ch): return ch=="_" or unicodedata.category(ch)[0] in "LMN"
    def replace(m):
        left=m.start()>0 and is_word(text[m.start()-1])
        right=m.end()<len(text) and is_word(text[m.end()])
        return m[0] if left or right else mapping[m[0]]
    return re.sub(r"जाएँ|आएँ",replace,text)

def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()

def main():
    mode=os.environ["PROBE_MODE"]
    root=Path("nasal-evidence")
    root.mkdir()
    report={"scope":"diagnostic_no_acceptance_override","asr":MODEL+"@"+REVISION,
            "language":"Hindi","mode":mode,"candidates":[]}
    def persist():
        (root/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    persist()
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    local=snapshot_download(MODEL,revision=REVISION,allow_patterns=["*.json","*.safetensors","merges.txt"])
    model=Qwen3ASRModel.from_pretrained(local,dtype=torch.bfloat16,device_map="cpu",
          max_inference_batch_size=1,max_new_tokens=192,attn_implementation="eager")
    os.environ["TTS_PROSODY_PROFILE"]="contextual"
    def eval_clip(path,text,negative=None):
        before=digest(path)
        out=model.transcribe(audio=str(path),language="Hindi")[0]
        if digest(path)!=before: raise ValueError("Audio changed during ASR")
        row=score(text,out.text,language="hindi")
        row.update(audio_sha256=before,detected_language=out.language)
        if negative is not None:
            row["opposite_status"]=score(negative,out.text,language="hindi")["status"]
        print(path.name,row["status"],out.text,flush=True)
        return row
    if mode=="native-replay":
        # The archived synthesis used two stock voices from the pinned model.
        # Only Hindi control/paragraphs; not assume other provider voice quality.
        for voice in ("satvik","charvi"):
            group={"voice":voice,"policy":"archived_mithi","controls":[],"regression":[]}
            report["candidates"].append(group)
            for i,text in enumerate(TEXTS):
                path=Path("native-wavs")/voice/f"{i:02d}.wav"
                group["controls"].append(eval_clip(path,text,TEXTS[i^1]))
                persist()
            group["controls_passed"]=all(r["status"]=="PASS" and r["opposite_status"]=="REVIEW" for r in group["controls"])
            # Independently test pronunciation of all three exact native archive sentences.
            for i,text in ((8,"गति का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।"),
                           (9,"ऊष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।"),
                           (13,"कल्पना करें कि आप किसी छोटे विद्यार्थी को ऊर्जा समझा रहे हैं और उसकी सहायता के लिए एक उपयोगी उदाहरण चुनिए।"),
                           (14,"एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना आप तारे का वर्णन कैसे करेंगे।")):
                group["regression"].append(eval_clip(Path("native-wavs")/voice/f"{i:02d}.wav",text))
                persist()
            group["full_passed"]=group["controls_passed"] and all(r["status"]=="PASS" for r in group["regression"])
            persist()
    else:
        voice="hi-IN-SwaraNeural"
        # Test the real provider on two fixed input spelling policies, with
        # identical semantics, not alternative output scoring per phrase.
        for policy in POLICIES:
            group={"voice":voice,"policy":policy,"controls":[],"regression":[]}
            report["candidates"].append(group)
            folder=root/policy
            folder.mkdir()
            def generate(index,text):
                spoken=input_text(text,policy)
                audio=folder/f"{index:02d}.wav"
                mp3=audio.with_suffix(".mp3")
                rate,pitch=_prosody(0,1,spoken)
                try:
                    asyncio.run(_synth_edge(spoken,voice,rate,pitch,mp3))
                    _to_wav(mp3,audio)
                finally:
                    mp3.unlink(missing_ok=True)
                return audio,spoken
            try:
                for i,text in enumerate(TEXTS):
                    path,spoken=generate(i,text)
                    row=eval_clip(path,text,TEXTS[i^1])
                    row["synthesis_input"]=spoken
                    group["controls"].append(row)
                    persist()
                group["controls_passed"]=(len({r["audio_sha256"] for r in group["controls"]})==len(TEXTS)
                    and all(r["status"]=="PASS" and r["opposite_status"]=="REVIEW" for r in group["controls"]))
                # Test the first 12 Hindi programme phrases in fixed order.
                if group["controls_passed"]:
                    for i,text in enumerate(itertools.islice(corpus_sentences("hindi"),12),8):
                        path,spoken=generate(i,text)
                        row=eval_clip(path,text)
                        row["synthesis_input"]=spoken
                        group["regression"].append(row)
                        persist()
                group["full_passed"]=group["controls_passed"] and len(group["regression"])==12 and all(
                        r["status"]=="PASS" for r in group["regression"])
            except Exception as exc:
                group["error"]=str(exc)[:500]
            persist()
if __name__=="__main__": main()
