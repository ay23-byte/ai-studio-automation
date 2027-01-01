"""Staged, review-only topic-to-documentary orchestration."""
import argparse
import json
from pathlib import Path
from src import code_video_docuframe_research as research
from src import code_video_docuframe_dossier as dossier
from src import code_video_docuframe_pipeline as pipeline
from src import code_video_docuframe as adapter
from src.production_v2.models import to_dict

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def save(path,data):
    with path.open("x",encoding="utf-8") as stream:
        json.dump(data,stream,ensure_ascii=False,indent=2,allow_nan=False)

def start(workspace,topic,*,leads=None,discover=False):
    # Unavailable sources must not reserve a workspace and block a later retry.
    if discover:
        if leads is not None:
            raise ValueError("Discovery cannot be combined with manual research leads")
        packet=research.collect(topic,discover=True)
    else:
        packet=research.collect(topic) if leads is None else research.collect(topic,leads=leads)
    root=Path(workspace)
    root.mkdir(parents=True,exist_ok=False)
    save(root/"research_packet.json",packet)
    save(root/"editorial_review.template.json",{
        "packet_sha256":dossier.digest(packet),"approved":False,
        "reviewer":"","thesis":"","claims":[
            {"source_index":i,"quote":row["passages"][0],"claim":"",
             "published_at":"","reliability":"unverified"}
            for i,row in enumerate(packet["sources"])]})
    return root/"research_packet.json"

def preview(workspace,review_path,*,language="en",localization=None):
    root=Path(workspace)
    packet=read(root/"research_packet.json")
    approved=dossier.convert(packet,read(Path(review_path)))
    data=to_dict(approved)
    checkpoint=root/"research_dossier.json"
    if checkpoint.exists():
        if read(checkpoint)!=data:
            raise ValueError("Existing dossier differs from approved review")
    else:
        save(checkpoint,data)
    return pipeline.build_preview(approved,root/"film",language=language,localization=localization)

def finish(workspace,*,approved=False):
    root=Path(workspace)
    if not (root/"research_dossier.json").is_file():
        raise ValueError("Missing reviewed dossier checkpoint")
    return adapter.finish(root/"film",approved=approved)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="stage",required=True)
    for stage in ("research","preview","finish"):
        cmd=sub.add_parser(stage)
        cmd.add_argument("--workspace",type=Path,required=True)
        if stage=="research":
            cmd.add_argument("--topic",required=True)
            cmd.add_argument("--leads",type=Path,help="Vetted HTTPS source leads JSON")
            cmd.add_argument("--discover",action="store_true",
                             help="Discover sources from free scholarly indexes")
        elif stage=="preview":
            cmd.add_argument("--review",type=Path,required=True)
        else:
            cmd.add_argument("--approve",action="store_true")
    a=p.parse_args()
    if a.stage=="research":
        supplied=None
        if a.leads:
            if a.leads.stat().st_size>65536:
                raise ValueError("Source lead list too large")
            supplied=json.loads(a.leads.read_text(encoding="utf-8"))
        print(start(a.workspace,a.topic,leads=supplied,discover=a.discover))
    elif a.stage=="preview":
        print(preview(a.workspace,a.review))
    else:
        print(finish(a.workspace,approved=a.approve))

if __name__=="__main__":
    main()
