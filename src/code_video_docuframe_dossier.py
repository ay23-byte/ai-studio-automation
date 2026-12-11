"""Review-bound research dossier conversion; quotation matching is not fact checking."""
import argparse
import hashlib
import json
from pathlib import Path
from src.production_v2.models import Source, Claim, ResearchDossier, to_dict
from src.production_v2.research import validate_dossier

def digest(packet):
    return hashlib.sha256(json.dumps(packet,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def convert(packet, review):
    if packet.get("status")!="REVIEW_REQUIRED" or review.get("packet_sha256")!=digest(packet):
        raise ValueError("Review does not match research packet")
    if review.get("approved") is not True or not str(review.get("reviewer","")).strip():
        raise ValueError("Explicit editorial approval required")
    rows=packet["sources"]
    sources={}
    claims=[]
    for i,item in enumerate(review["claims"],1):
        index=item["source_index"]
        if type(index) is not int or not 0<=index<len(rows):
            raise ValueError("Unknown source index")
        row=rows[index]
        quote=item["quote"].strip()
        if not quote or not any(quote in passage for passage in row["passages"]):
            raise ValueError("Quote absent from retrieved passages")
        sid=f"S{index+1}"
        source=Source(sid,row["title"],row["publisher"],row["url"],item["published_at"],item["reliability"])
        if source.reliability not in {"primary","official","reputable"}:
            raise ValueError("Strong reviewed source required")
        if sid in sources and sources[sid]!=source:
            raise ValueError("Inconsistent source metadata")
        sources[sid]=source
        claims.append(Claim(f"C{i}",item["claim"],"established",[sid],quote))
    if len(claims)<3 or len({s.publisher.casefold() for s in sources.values()})<3:
        raise ValueError("Three reviewed claims and distinct publishers required")
    dossier=ResearchDossier(packet["topic"],"documentary",review["thesis"],list(sources.values()),claims,demo_mode=False)
    result=validate_dossier(dossier,min_sources=3)
    if not result.accepted:
        raise ValueError("; ".join(result.issues))
    return dossier

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--packet",type=Path,required=True)
    p.add_argument("--review",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    dossier=convert(json.loads(a.packet.read_text(encoding="utf-8")),json.loads(a.review.read_text(encoding="utf-8")))
    with a.output.open("x",encoding="utf-8") as stream:
        json.dump(to_dict(dossier),stream,ensure_ascii=False,indent=2)

if __name__=="__main__":
    main()
