"""Stage reviewed graphics inputs and research leads outside the render loop."""
import argparse
import json
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.source_assets import lighting, osm_node, series
from core.source_catalog import discover


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="provider", required=True)
    search = sub.add_parser("search")
    search.add_argument("topic")
    search.add_argument("catalogs")
    sub.add_parser("osm").add_argument("node", type=int)
    light = sub.add_parser("polyhaven")
    light.add_argument("asset")
    light.add_argument("output", type=Path)
    for provider in ("owid", "worldbank"):
        chart = sub.add_parser(provider)
        chart.add_argument("slug")
        chart.add_argument("country")
        chart.add_argument("start", type=int)
        chart.add_argument("end", type=int)
        chart.add_argument("ref")
        if provider == "owid":
            chart.add_argument("metric")
    args = parser.parse_args()
    if args.provider == "search":
        result = discover(args.topic, args.catalogs.split(","))
        if not result:
            raise SystemExit("No matching leads")
    elif args.provider == "osm":
        result = osm_node(args.node)
    elif args.provider == "polyhaven":
        result = lighting(args.asset, args.output)
    else:
        result = series(args.provider, args.slug, args.country, args.start, args.end,
                        getattr(args, "metric", None), args.ref)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
