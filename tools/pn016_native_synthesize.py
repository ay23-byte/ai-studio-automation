"""Generate a small fixed native-speaker control set, separate from ASR."""
import json
import sys
from pathlib import Path
import torch
torch.set_num_threads(4)
torch.set_num_interop_threads(1)
root=Path(sys.argv[1])
sys.path.insert(0, str(root/'model'))
from run import Mithi
voice=Mithi(device="cpu")
prompts=json.loads((root/'prompts.json').read_text())
for speaker in ("satvik", "charvi"):
    output=root/'native-wavs'/speaker
    output.mkdir(parents=True, exist_ok=False)
    for i,row in enumerate(prompts):
        spoken=row["text"].replace("light","लाइट").replace("air के","एयर के")
        if row["language"]=="english":
            spoken=row["text"]
        waveform=voice.synthesize(spoken,lang="en" if row["language"]=="english" else "hi",voice=speaker)
        voice.save(waveform,str(output/f"{i:02d}.wav"))
        print(speaker,i,flush=True)
