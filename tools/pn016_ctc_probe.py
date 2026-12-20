"""Measure CTC acoustic evidence for known minimal pairs. Diagnostic, never PASS."""
import json
import math
import subprocess
import hashlib
from pathlib import Path
from tools.narration_hindi_qualification import CONTRASTS, DIAGNOSTIC_CTC, DIAGNOSTIC_CTC_REVISION
from src.narration_secondary_asr import _load

def main():
    import numpy as np
    import torch
    from huggingface_hub import snapshot_download
    torch.set_num_threads(4)
    root = Path("ctc-diagnostic")
    root.mkdir()
    report = {"scope": "acoustic_scores_only_not_a_gate", "voices": [], "model": DIAGNOSTIC_CTC+"@"+DIAGNOSTIC_CTC_REVISION}
    try:
        local = snapshot_download(DIAGNOSTIC_CTC, revision=DIAGNOSTIC_CTC_REVISION,
                                  allow_patterns=["*.json","pytorch_model.bin"])
        processor, model = _load(local)
        tok = processor.tokenizer
        blank = model.config.pad_token_id
        for folder in sorted(Path("archived/hindi-qualification").iterdir()):
            if not folder.is_dir():
                continue
            record = {"voice":folder.name, "pairs":[]}
            report["voices"].append(record)
            for i,(plain,nasal) in enumerate(CONTRASTS):
                pair = {"plain":plain, "nasal":nasal, "rows":[]}
                record["pairs"].append(pair)
                variants=[]
                for k,text in enumerate(dict.fromkeys((plain,nasal,nasal.replace("ँ","ं")))):
                    clean = text.strip("।.!?")
                    ids = tok(clean, add_special_tokens=False).input_ids
                    if not ids or tok.unk_token_id in ids or blank in ids:
                        pair.setdefault("unrepresentable",[]).append(clean)
                        if k == 0:
                            break
                        continue
                    variants.append(list(ids))
                if len(variants)<2:
                    pair["error"]="CTC vocabulary cannot represent both sides of this contrast"
                    continue
                for j in (0,1):
                    path = folder/f"{2*i+j}.wav"
                    samples=np.frombuffer(subprocess.run(["ffmpeg","-v","error","-i",str(path),"-ac","1","-ar","16000","-f","f32le","pipe:1"],capture_output=True,check=True).stdout,dtype="<f4").copy()
                    with torch.inference_mode():
                        logits = model(**processor(samples,sampling_rate=16000,return_tensors="pt")).logits
                        probs=logits.log_softmax(dim=-1).transpose(0,1)
                        values=[]
                        for ids in variants:
                            loss=torch.nn.functional.ctc_loss(probs,torch.tensor(ids,dtype=torch.long),
                               torch.tensor([probs.shape[0]]),torch.tensor([len(ids)]),blank=blank,reduction="sum")
                            values.append(-float(loss))
                        if not all(math.isfinite(v) for v in values):
                            raise ValueError("Non-finite CTC log likelihood")
                        score=max(values[1:])-values[0]
                        pair["rows"].append({"control":j,"audio_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
                            "greedy":processor.batch_decode(logits.argmax(dim=-1))[0],
                            "log_probabilities":values,"relative_nasal_margin":score})
                pair["margin_separation"] = pair["rows"][1]["relative_nasal_margin"]-pair["rows"][0]["relative_nasal_margin"]
                print(folder.name,plain,nasal,pair["margin_separation"],flush=True)
    except Exception as exc:
        report["error"]=f"{type(exc).__name__}: {exc}"
        raise
    finally:
        (root/"ctc_scores.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
if __name__=="__main__": main()
