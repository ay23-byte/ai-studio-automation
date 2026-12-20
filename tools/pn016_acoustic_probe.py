"""Read-only PN-016 diagnostic: replay fixed failures and test explicit phoneme TTS.
This is never a duration matrix pass or production release.
"""
import argparse
import hashlib
import json
from pathlib import Path
from functools import lru_cache

from tools.narration_duration_acceptance import provision_primary_asr, GENERAL_ASR, primary_asr_id
from tools.narration_hindi_qualification import CONTROLS
from src.narration_phrase_qa import score

REPO = "hexgrad/Kokoro-82M"
REVISION = "8542409da2986c0ab5d41b3cf0411f7a58caab38"
VOICES = ("hm_omega", "hm_psi", "hf_alpha", "hf_beta")
HOLDOUT = (
    "इस तरह हर प्रश्न का जवाब दे सके।",
    "इस तरह हर प्रश्न का जवाब दे सकें।",
    "फिर समय पर लौट आए।",
    "फिर समय पर लौट आएँ।",
    "गति का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।",
    "ऊष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।",
)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    import numpy as np
    import soundfile as sf
    import torch
    from huggingface_hub import snapshot_download
    from faster_whisper import WhisperModel
    from kokoro import KModel, KPipeline
    p = argparse.ArgumentParser()
    p.add_argument("--asr", choices=["general", "vaani"], required=True)
    p.add_argument("--archived", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    root = args.output
    root.mkdir(parents=True, exist_ok=False)
    report = {"scope":"diagnostic_only_not_matrix_acceptance", "asr": args.asr,
              "kokoro_model": REPO+"@"+REVISION, "existing": [], "generated": [], "errors":[]}
    def save():
        (root/"report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n",encoding="utf-8")
    try:
        torch.set_num_threads(4)
        if args.asr == "general":
            decoder_path = snapshot_download(GENERAL_ASR, allow_patterns=["*.json","*.txt","*.bin"])
        else:
            decoder_path = provision_primary_asr("hindi", root.parent, snapshot_download)
        decoder = WhisperModel(decoder_path, device="cpu", compute_type="int8", local_files_only=True,
                               cpu_threads=4)
        def inspect(path, text):
            before = digest(path)
            segments, _ = decoder.transcribe(str(path), language="hi",
                condition_on_previous_text=False, beam_size=5)
            transcript = " ".join(segment.text for segment in segments)
            if before != digest(path):
                raise RuntimeError("Audio fingerprint changed")
            result = score(text, transcript, language="hindi")
            result["audio_sha256"] = before
            return result
        # Immutable actual audio, rather than regenerating the already failed voices.
        for directory in sorted((args.archived/"hindi-qualification").iterdir()):
            if not directory.is_dir():
                continue
            rows = []
            for i, text in enumerate(CONTROLS):
                path = directory/f"{i}.wav"
                rows.append(inspect(path, text))
            report["existing"].append({"voice":directory.name, "rows":rows})
            save()
        local = Path(snapshot_download(REPO, revision=REVISION,
            allow_patterns=["config.json", "kokoro-v1_0.pth", *[f"voices/{v}.pt" for v in VOICES]]))
        model = KModel(repo_id=REPO, config=str(local/"config.json"), model=str(local/"kokoro-v1_0.pth")).to("cpu").eval()
        pipe = KPipeline(lang_code="h", repo_id=REPO, model=model, device="cpu")
        for voice in VOICES:
            folder = root/voice
            folder.mkdir()
            rows = []
            for i, text in enumerate(tuple(CONTROLS)+HOLDOUT):
                path = folder/f"{i}.wav"
                try:
                    # Fixed input, fixed voice, no reference conditioning, no text rewriting.
                    parts = list(pipe(text, voice=str(local/"voices"/f"{voice}.pt"), speed=1.0,
                                      split_pattern=r"\n+"))
                    if not parts or any(x.audio is None for x in parts):
                        raise RuntimeError("No complete audio")
                    audio = np.concatenate([x.audio.detach().cpu().numpy().reshape(-1) for x in parts])
                    if len(audio) < 4800 or not np.isfinite(audio).all():
                        raise RuntimeError("Invalid diagnostic audio")
                    sf.write(str(path), audio, 24000, subtype="PCM_16")
                    row = inspect(path, text)
                    row["phonemes"] = [x.phonemes for x in parts]
                    if i < 8:
                        opposite = (tuple(CONTROLS)+HOLDOUT)[i ^ 1]
                        row["opposite_status"] = score(opposite, row["observed_transcript"], language="hindi")["status"]
                    rows.append(row)
                except Exception as exc:
                    rows.append({"status":"ERROR", "expected_transcript":text, "error":str(exc)[:400]})
                print(voice, i, rows[-1].get("status"), rows[-1].get("observed_transcript"), flush=True)
            report["generated"].append({"voice":voice,"rows":rows,
                "qualified":all(r["status"]=="PASS" and (i>=8 or r.get("opposite_status")=="REVIEW") for i,r in enumerate(rows))})
            save()
    except Exception as exc:
        report["errors"].append(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        save()

if __name__ == "__main__":
    main()
