"""Conservative V2 to Docuframe conversion; no invented facts or source URLs."""
import json
from pathlib import Path
from urllib.parse import urlsplit
from src.production_v2.models import ResearchDossier, Script

def convert(dossier: ResearchDossier, script: Script, *, lang="en", vertical=False):
    if dossier.demo_mode or dossier.rejected_reason or script.metadata.get("demo_mode"):
        raise ValueError("Rejected or demonstration research")
    if lang not in ("en","hi"):
        raise ValueError("Unsupported language")
    sources={s.id:s for s in dossier.sources}
    claims={c.id:c for c in dossier.claims}
    if len(sources)!=len(dossier.sources) or len(claims)!=len(dossier.claims):
        raise ValueError("Duplicate research IDs")
    facts={}
    lines=[]
    beats=[]
    seen=set()
    for line_number, scene in enumerate(script.scenes, 1):
        if not scene.id or scene.id in seen:
            raise ValueError("Missing or duplicate scene ID")
        seen.add(scene.id)
        ids=scene.visual.claim_ids
        narration=scene.narration.strip()
        if not narration:
            raise ValueError("Empty narration")
        if not ids:
            # Do not automatically relabel unsourced factual narration as opinion.
            if scene.id in ("scene_hook","scene_takeaway"):
                continue
            raise ValueError("Unlinked narration: "+scene.id)
        publishers=[]
        for cid in ids:
            c=claims.get(cid)
            if not c or c.status!="established" or c.demonstration_only or not c.evidence.strip():
                raise ValueError("Unverified claim: "+cid)
            refs=[]
            for sid in c.source_ids:
                s=sources.get(sid)
                if not s or s.reliability not in ("primary","official","reputable","independent"):
                    raise ValueError("Unverified source: "+sid)
                url=urlsplit(s.url)
                if url.scheme!="https" or not url.hostname or url.username or url.password or not s.publisher.strip() or not s.title.strip():
                    raise ValueError("Invalid source metadata")
                refs.append(dict(publisher=s.publisher,title=s.title,url=s.url,
                                 author=s.author,retrieved_at=s.retrieved_at,
                                 licensing=s.licensing))
                publishers.append(s.publisher)
            if not refs:
                raise ValueError("Missing sources: "+cid)
            facts[cid]=dict(id=cid,claim=c.text,sources=refs)
        # Pinned upstream Docuframe uses numeric narration IDs in filenames,
        # timing, captions and ffmpeg segments (segNN.wav); source scene IDs
        # are not valid for those integer-only fields.
        lines.append(dict(id=line_number,text=narration,spoken=narration,facts=list(ids)))
        beats.append(dict(scene="title",chapter=False,line=line_number,text=claims[ids[0]].text,
                          source="; ".join(dict.fromkeys(publishers))))
    if not lines:
        raise ValueError("No sourced narration")
    return {"facts.json":{"topic":dossier.topic,"facts":list(facts.values())},
            # Upstream voice.lines_of explicitly accesses take["take"]; it
            # does not accept a take["id"] field. Preserve exact contract.
            "script.json":{"title":script.title,"lang":lang,
                           "takes":[{"take":"T01_main","lines":lines}]},
            "film.json":{"style":"studio-dark",
                         "format":"9:16" if vertical else "16:9",
                         "lang":lang,"beats":beats}}

def write_inputs(dossier,script,destination,**options):
    data=convert(dossier,script,**options)
    destination=Path(destination)
    destination.mkdir(parents=True,exist_ok=False)
    for name,value in data.items():
        (destination/name).write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf-8")
    return destination
