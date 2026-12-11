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

def build_preview(dossier, project, *, config=None, title="", language="en", localization=None):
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
    if language != "en":
        from src.code_video_docuframe_language import localize
        data=localize(data,localization or {},language)
    project=Path(project)
    if project.exists():
        if not project.is_dir():
            raise ValueError("Existing project path is not a directory")
        # Resume only the exact generated input from the approved dossier and
        # localization. Never silently reuse an unrelated or edited project.
        for name in ("facts.json", "script.json", "film.json"):
            candidate=project/name
            if not candidate.is_file() or candidate.stat().st_size>2000000:
                raise ValueError("Incomplete existing Docuframe project; manual recovery required")
            try:
                original=json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError,UnicodeError,ValueError) as exc:
                raise ValueError("Invalid existing Docuframe project input") from exc
            if original!=data[name]:
                raise ValueError("Existing Docuframe project differs from approved research")
        prepared=project
    else:
        prepared=adapter.prepare(project.parent,project.name,data["facts.json"],data["script.json"],data["film.json"])
    adapter.preview(prepared)
    return prepared

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dossier",type=Path,required=True)
    parser.add_argument("--project",type=Path,required=True)
    parser.add_argument("--title",default="")
    parser.add_argument("--language",choices=["en","hi","hinglish"],default="en")
    parser.add_argument("--localization",type=Path)
    args=parser.parse_args()
    dossier=dossier_from_dict(json.loads(args.dossier.read_text(encoding="utf-8")))
    print(build_preview(dossier,args.project,title=args.title,language=args.language,localization=json.loads(args.localization.read_text(encoding="utf-8")) if args.localization else None))

if __name__=="__main__":
    main()
