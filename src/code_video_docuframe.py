"""Optional Docuframe orchestration for prepared, sourced project data."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from core.ffmpeg_utils import probe_streams

def command(*args, timeout=120):
    env={k:os.environ[k] for k in ("PATH","HOME","USERPROFILE","SYSTEMROOT","WINDIR","LANG","TMPDIR","TEMP") if k in os.environ}
    # Bounded timeout (Phase 1): prevent runaway/stalled docuframe jobs.
    timeout = min(21600, max(60, int(timeout)))
    subprocess.run(["docuframe",*map(str,args)],check=True,timeout=timeout,env=env)

def prepare(root,name,facts,script,film):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}",name):
        raise ValueError("Invalid project name")
    root=Path(root).resolve()
    root.mkdir(parents=True,exist_ok=True)
    project=root/name
    if project.exists():
        raise FileExistsError(project)
    for data in (facts,script,film):
        if not isinstance(data,(dict,list)):
            raise ValueError("Expected structured project JSON")
        if len(json.dumps(data,allow_nan=False))>2000000:
            raise ValueError("Project input too large")
    command("doctor")
    command("new",project)
    # Docuframe new starts from its historical demo template. Never leave
    # unrelated photo entries (or implicit archive-download requests) in a
    # converted project. The current converter uses code-drawn title beats;
    # licensed photos must be added through a separate reviewed asset step.
    (project/"photos.json").write_text(
        json.dumps({"grade":"auto","photos":[]},indent=2)+"\n",
        encoding="utf-8")
    for filename,data in (("facts.json",facts),("script.json",script),("film.json",film)):
        (project/filename).write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf-8")
    # Pinned upstream 'docuframe check' exits non-zero before narration has
    # produced audio/timing.json, even with --no-frames. At preparation time,
    # validate the exact JSON files and numeric timing identifiers instead.
    # The real Docuframe check runs after narration and final rendering.
    for name in ("facts.json", "script.json", "film.json"):
        json.loads((project/name).read_text(encoding="utf-8"))
    takes=script.get("takes")
    if not isinstance(takes,list) or not takes:
        raise ValueError("Docuframe requires a nonempty set of takes")
    ids=[]
    for take in takes:
        if not isinstance(take,dict) or not isinstance(take.get("take"),str) or not take["take"].strip():
            raise ValueError("Docuframe take identifier required")
        for line in take.get("lines",[]):
            if type(line.get("id")) is not int or line["id"] <= 0:
                raise ValueError("Docuframe line ids must be positive integers")
            ids.append(line["id"])
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Docuframe requires unique numeric narration lines")
    if any(beat.get("line") not in ids for beat in film.get("beats",[])):
        raise ValueError("Docuframe visual beat references unknown narration line")
    return project

def preview(project):
    project=Path(project).resolve(strict=True)
    command("doctor")
    # The docuframe make workflow performs its timed checks after voice and
    # narration are synthesized. Pre-timing check is invalid upstream.
    command("make","--project",project,timeout=7200)

def finish(project,*,approved=False):
    if approved is not True:
        raise ValueError("Explicit still review approval required")
    project=Path(project).resolve(strict=True)
    command("make","--project",project,"--approve",timeout=14400)
    command("check","--project",project)
    out=project/"out"
    for name in ("captions.srt","captions.vtt","manifest.json","check.md"):
        if not (out/name).is_file() or not (out/name).stat().st_size:
            raise RuntimeError("Missing output: "+name)
    manifest=json.loads((out/"manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest,dict) or not manifest:
        raise RuntimeError("Invalid manifest")
    if "✗" in (out/"check.md").read_text(encoding="utf-8"):
        raise RuntimeError("Docuframe check contains failures")
    if not (out/"youtube").is_dir():
        raise RuntimeError("Missing YouTube review package")
    videos=list(out.glob("*_16x9.mp4"))+list(out.glob("*_9x16.mp4"))
    if not videos:
        raise RuntimeError("No rendered video")
    for video in videos:
        info=probe_streams(video)
        if not info["has_video"] or not info["has_audio"] or not 1<=info["duration_seconds"]<=1800:
            raise RuntimeError("Invalid documentary media")
    return videos

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage",choices=["prepare","preview","finish"])
    p.add_argument("--project",type=Path,required=True)
    p.add_argument("--inputs",type=Path)
    p.add_argument("--approve",action="store_true")
    a=p.parse_args()
    if a.stage=="prepare":
        if not a.inputs:
            p.error("--inputs required")
        data=[json.loads((a.inputs/n).read_text(encoding="utf-8")) for n in ("facts.json","script.json","film.json")]
        prepare(a.project.parent,a.project.name,*data)
    elif a.stage=="preview":
        preview(a.project)
    else:
        finish(a.project,approved=a.approve)

if __name__=="__main__":
    main()
