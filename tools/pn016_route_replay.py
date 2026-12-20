"""Diagnostic proof of fixed ASR language routing on archived real audio."""
import json
from pathlib import Path
from huggingface_hub import snapshot_download
from src.narration_phrase_qa import inspect_phrases, score, _load_local_whisper

def main():
    root=Path("route-evidence")
    root.mkdir()
    model=Path(snapshot_download("Systran/faster-whisper-large-v3",allow_patterns=["*.json","*.txt","*.bin"]))
    recognizer=_load_local_whisper(str(model.resolve()))
    # Same audio and recognizer, one changed parameter: predetermined source language.
    history=next(Path("archived/evidence").glob("narration-qa-*/repair/repair_report.json"))
    data=json.loads(history.read_text())
    rows=[]
    for rejected in data["rejected_audio"]:
        i=rejected["phrase_index"]
        text=data["history"][i]["attempts"][0]["qa"]["phrases"][0]["expected_transcript"]
        path=history.parent/rejected["audio"]
        segments,info=recognizer.transcribe(str(path),language=None,condition_on_previous_text=False,beam_size=5)
        automatic=score(text," ".join(s.text for s in segments),language="hinglish")
        routed=inspect_phrases([{"audio":str(path),"expected":text}],model,"hinglish")["phrases"][0]
        rows.append({"phrase_index":i,"automatic_language":info.language,
                     "automatic":automatic,"routed":routed})
        print(i, info.language, automatic["word_error_rate"],routed["recognition_language"],routed["word_error_rate"],flush=True)
        (root/"replay.json").write_text(json.dumps({"scope":"diagnostic_only_not_matrix_pass","rows":rows},ensure_ascii=False,indent=2)+"\n")
if __name__=="__main__":
    main()
