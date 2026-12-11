"""Collect live evidence for Docuframe without certifying unreviewed claims."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit
from core.documentary_research_engine import (
    documentary_reference_leads, documentary_source_packet, fetch_source_page,
)

def validate_leads(leads):
    if not isinstance(leads,list) or not 3<=len(leads)<=12:
        raise ValueError("Provide three to twelve independently sourced leads")
    normalized=[]
    for row in leads:
        if not isinstance(row,dict) or set(row)!={"publisher","title","url"}:
            raise ValueError("Every source lead needs publisher, title and HTTPS URL")
        publisher,title,url=(row[key] for key in ("publisher","title","url"))
        if not isinstance(publisher,str) or not 1<=len(publisher.strip())<=120:
            raise ValueError("Invalid source publisher")
        if not isinstance(title,str) or not 1<=len(title.strip())<=240:
            raise ValueError("Invalid source title")
        if not isinstance(url,str) or not 1<=len(url)<=1000:
            raise ValueError("Invalid source URL")
        parts=urlsplit(url)
        if parts.scheme!="https" or not parts.hostname or parts.username or parts.password:
            raise ValueError("Source leads must use public HTTPS URLs")
        normalized.append({"publisher":publisher.strip(),"title":title.strip(),"url":url})
    if len({row["publisher"].casefold() for row in normalized})<3:
        raise ValueError("At least three distinct publishers required")
    if len({row["url"] for row in normalized})!=len(normalized):
        raise ValueError("Source URLs must be distinct")
    return normalized


def collect(topic, *, fetcher=fetch_source_page, leads=None):
    if not isinstance(topic,str):
        raise ValueError("Topic must be text")
    topic=topic.strip()
    if not topic or len(topic)>500:
        raise ValueError("Topic must contain 1–500 characters")
    if leads is None:
        leads=documentary_reference_leads(topic)
        if not leads:
            raise ValueError("No curated research leads for this topic; supply reviewed HTTPS source leads")
    else:
        leads=validate_leads(leads)
    packet=documentary_source_packet(leads,fetcher,topic=topic)
    publishers={row["publisher"].casefold() for row in packet}
    if len(publishers)<3:
        raise ValueError("Fewer than three distinct publishers yielded relevant passages")
    return {"topic":topic,"status":"REVIEW_REQUIRED","sources":packet,
            "limitations":["Retrieved passages are not semantic fact verification",
                           "Publication dates and claim support require editorial review"]}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic",required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--leads",type=Path,help="review-only manual source leads for an unlisted topic")
    args=parser.parse_args()
    provided=None
    if args.leads:
        if args.leads.stat().st_size>65536:
            raise ValueError("Source lead list too large")
        provided=json.loads(args.leads.read_text(encoding="utf-8"))
    packet=collect(args.topic,leads=provided)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as stream:
        json.dump(packet,stream,ensure_ascii=False,indent=2)
        stream.write("\n")

if __name__=="__main__":
    main()
