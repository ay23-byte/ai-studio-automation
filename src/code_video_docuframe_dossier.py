"""Review-bound research dossier conversion; quotation matching is not fact checking."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from src.production_v2.models import Source, Claim, ResearchDossier, to_dict
from src.production_v2.research import validate_dossier

def digest(packet):
    return hashlib.sha256(json.dumps(packet,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def _numbers(text):
    """Conservative numeric evidence guard, not a semantic fact checker."""
    return set(re.findall(r"(?<!\w)\d+(?:[.,]\d+)?%?(?!\w)", text))


def convert(packet, review):
    if not isinstance(packet, dict) or not isinstance(review, dict):
        raise ValueError("Research packet and editorial review must be objects")
    if packet.get("status")!="REVIEW_REQUIRED" or review.get("packet_sha256")!=digest(packet):
        raise ValueError("Review does not match research packet")
    reviewer=review.get("reviewer")
    if review.get("approved") is not True or not isinstance(reviewer,str) or not reviewer.strip():
        raise ValueError("Explicit editorial approval required")
    thesis=review.get("thesis")
    if not isinstance(thesis,str) or not 1<=len(thesis.strip())<=2000:
        raise ValueError("An editorial thesis is required")
    rows=packet["sources"]
    sources={}
    claims=[]
    claim_rows=review.get("claims")
    if not isinstance(claim_rows,list) or not 3<=len(claim_rows)<=100:
        raise ValueError("Expected three to 100 reviewed claims")
    normalized=set()
    for i,item in enumerate(claim_rows,1):
        if not isinstance(item,dict):
            raise ValueError("Invalid claim review")
        index=item["source_index"]
        if type(index) is not int or not 0<=index<len(rows):
            raise ValueError("Unknown source index")
        row=rows[index]
        if not isinstance(item.get("quote"),str) or not isinstance(item.get("claim"),str):
            raise ValueError("Claim and quote must be text")
        quote=item["quote"].strip()
        claim=item["claim"].strip()
        if not 1<=len(claim)<=600 or claim.casefold() in normalized:
            raise ValueError("Empty, excessive or duplicate reviewed claim")
        normalized.add(claim.casefold())
        if not _numbers(claim).issubset(_numbers(quote)):
            raise ValueError("Claim contains numerical details absent from cited passage")
        if not quote or not any(quote in passage for passage in row["passages"]):
            raise ValueError("Quote absent from retrieved passages")
        sid=f"S{index+1}"
        passages=row.get("passages") or []
        source=Source(sid,row["title"],row["publisher"],row["url"],item["published_at"],item["reliability"],
                      author=str(item.get("author","") or row.get("author","") or "").strip(),
                      retrieved_at=str(row.get("retrieved_at","") or "").strip(),
                      licensing=str(row.get("license","") or row.get("licensing","") or "").strip()
                                or "terms: see publisher page",
                      retrieval_status="ok",
                      evidence_passage=str(passages[0] if passages else "").strip()[:280])
        if source.reliability not in {"primary","official","reputable"}:
            raise ValueError("Strong reviewed source required")
        if sid in sources and sources[sid]!=source:
            raise ValueError("Inconsistent source metadata")
        sources[sid]=source
        claims.append(Claim(f"C{i}",claim,"established",[sid],quote))
    if len(claims)<3 or len({s.publisher.casefold() for s in sources.values()})<3:
        raise ValueError("Three reviewed claims and distinct publishers required")
    dossier=ResearchDossier(packet["topic"],"documentary",thesis.strip(),list(sources.values()),claims,demo_mode=False)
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
