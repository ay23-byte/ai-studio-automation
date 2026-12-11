"""Collect live evidence for Docuframe without certifying unreviewed claims."""
import argparse
import json
from pathlib import Path
from core.documentary_research_engine import (
    documentary_reference_leads, documentary_source_packet, fetch_source_page,
)

def collect(topic, *, fetcher=fetch_source_page):
    topic=topic.strip()
    if not topic or len(topic)>500:
        raise ValueError("Topic must contain 1–500 characters")
    leads=documentary_reference_leads(topic)
    if not leads:
        raise ValueError("No curated research leads for this topic")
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
    args=parser.parse_args()
    packet=collect(args.topic)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as stream:
        json.dump(packet,stream,ensure_ascii=False,indent=2)
        stream.write("\n")

if __name__=="__main__":
    main()
