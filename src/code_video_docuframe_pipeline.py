"""Review-only documentary entry point for an existing research dossier."""
import argparse
import json
from pathlib import Path
from src.production_v2.config import V2Config
from src.production_v2.pipeline import dossier_from_dict
from src.production_v2.research import validate_dossier
from src.production_v2.script_engine import build_script, validate_script
from src.code_video_docuframe_convert import convert
from src import code_video_docuframe as adapter

def build_preview(dossier, project, *, config=None, title=""):
    config=config or V2Config.from_env()
    config.assert_safe()
    if dossier.demo_mode or dossier.content_type not in ("documentary","news_short","physics_short"):
        raise ValueError("Production research dossier required")
    rules=config.rules_for(dossier.content_type)
    research=validate_dossier(dossier,min_sources=rules.min_sources)
    if not research.accepted:
        raise ValueError("Research rejected: "+"; ".join(research.issues))
    script=build_script(dossier,config,title=title)
    assessment=validate_script(script,dossier,rules)
    if not assessment.accepted:
        raise ValueError("Script rejected: "+"; ".join(assessment.issues))
    # Existing V2 script builder produces English, not translated Hindi.
    data=convert(dossier,script,lang="en",vertical=dossier.content_type!="documentary")
    project=Path(project)
    prepared=adapter.prepare(project.parent,project.name,data["facts.json"],data["script.json"],data["film.json"])
    adapter.preview(prepared)
    return prepared

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dossier",type=Path,required=True)
    parser.add_argument("--project",type=Path,required=True)
    parser.add_argument("--title",default="")
    args=parser.parse_args()
    dossier=dossier_from_dict(json.loads(args.dossier.read_text(encoding="utf-8")))
    print(build_preview(dossier,args.project,title=args.title))

if __name__=="__main__":
    main()
