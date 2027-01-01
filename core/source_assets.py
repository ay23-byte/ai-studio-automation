"""Explicit, bounded imports for editorial graphics. No network during rendering."""
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re


def series(provider, slug, country, start, end, metric, ref):
    from core.source_catalog import fetch
    if not (re.fullmatch("[A-Z]{3}", country) and 1 <= start < end <= start + 11
            and re.fullmatch(r"S[1-9]\d*", ref)):
        raise ValueError("Supply ISO3 country, 2–12 consecutive years and an existing S-number")
    data = {}
    if provider == "worldbank" and re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*", slug):
        url = f"https://api.worldbank.org/v2/country/{country}/indicator/{slug}"
        url += f"?date={start}:{end}&format=json&per_page=100"
        header, rows = json.loads(fetch(url))
        if header["pages"] != 1 or not rows:
            raise ValueError("Incomplete World Bank series")
        title, unit = rows[0]["indicator"]["value"], rows[0]["unit"]
        credit = "World Bank · " + slug
        citation = dict(indicator=slug, database=header["sourceid"], updated=header["lastupdated"])
        for row in rows:
            year = int(row["date"])
            if (row["countryiso3code"] != country or row["indicator"]["id"] != slug
                    or year in data or type(row["value"]) not in (int, float) or row["unit"] != unit):
                raise ValueError("Unexpected World Bank row")
            data[year] = row["value"]
    elif provider == "owid" and re.fullmatch("[a-z0-9_-]+", slug):
        root = "https://ourworldindata.org/grapher/" + slug
        url = root + ".csv"
        meta = json.loads(fetch(root + ".metadata.json"))
        citation = meta["chart"]["citation"]
        columns = list(meta["columns"].values())
        reader = csv.DictReader(io.StringIO(fetch(url, limit=12_000_000).decode("utf-8-sig")))
        fields = reader.fieldnames or []
        if (not citation or fields[:3] != ["Entity", "Code", "Year"] or fields[3:] != [metric]
                or len(columns) != 1):
            raise ValueError("Require one exact metric and original producer citation")
        title, unit = metric, columns[0].get("unit", "")
        credit = "Our World in Data · " + slug
        for row in reader:
            if row["Code"] == country and start <= int(row["Year"]) <= end:
                year = int(row["Year"])
                if year in data:
                    raise ValueError("Ambiguous OWID data")
                data[year] = float(row[metric])
    else:
        raise ValueError("Invalid dataset identifier")
    years = list(range(start, end + 1))
    if sorted(data) != years or not all(math.isfinite(x) for x in data.values()):
        raise ValueError("Missing or invalid observations")
    return dict(chart_spec=dict(chart_type="line", title=f"{title} ({country})", unit=unit,
                                labels=list(map(str, years)), values=[data[y] for y in years],
                                source=credit, source_refs=[ref]),
                source=dict(url=url, citation=citation, source_id=ref, rights_review_required=True))


def osm_place(document, expected=None):
    node, = document["elements"]
    ident = node["id"]
    lat, lon = node["lat"], node["lon"]
    tags = node["tags"]
    name = tags.get("name:en") or tags.get("name")
    if (node["type"] != "node" or type(ident) is not int or ident <= 0
            or (expected is not None and ident != expected) or not isinstance(name, str) or not name.strip()
            or type(lat) not in (int, float) or type(lon) not in (int, float)
            or not -84 <= lat <= 84 or not -180 <= lon <= 180
            or not re.fullmatch(r"https?://opendatacommons.org/licenses/odbl/1-0/?", document["license"])):
        raise ValueError("Invalid named OSM node")
    return dict(name=name, lat=lat, lon=lon, population=0, country="", osm_id=ident)


def osm_node(ident):
    from core.source_catalog import fetch
    if type(ident) is not int or ident <= 0:
        raise ValueError("Positive node ID required")
    doc = json.loads(fetch(f"https://www.openstreetmap.org/api/0.6/node/{ident}.json", limit=250000))
    osm_place(doc, ident)
    return doc


def _hdri_url(asset):
    if not re.fullmatch("[a-z0-9_]+", asset):
        raise ValueError("Invalid Poly Haven asset")
    return f"https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/1k/{asset}_1k.hdr"


def lighting(asset, path):
    from core.source_catalog import fetch
    url = _hdri_url(asset)
    info = json.loads(fetch("https://api.polyhaven.com/files/" + asset))["hdri"]["1k"]["hdr"]
    if (info["url"] != url or not 0 < info["size"] <= 12000000 or path.suffix != ".hdr"
            or path.exists() or Path(str(path)+".json").exists()):
        raise ValueError("Expected new .hdr path and Poly Haven 1k asset")
    data = fetch(url, limit=info["size"])
    if (len(data) != info["size"] or not data.startswith(b"#?RADIANCE")
            or hashlib.md5(data, usedforsecurity=False).hexdigest() != info["md5"]):
        raise ValueError("Invalid HDRI or provider checksum mismatch")
    receipt = dict(asset=asset, url=url, provider="Poly Haven", license="CC0",
                   page="https://polyhaven.com/a/"+asset, sha256=hashlib.sha256(data).hexdigest())
    with path.open("xb") as file:
        file.write(data)
    with Path(str(path)+".json").open("x") as file:
        json.dump(receipt, file)
    return receipt


def verified_light(filename):
    path = Path(filename).resolve(strict=True)
    info = json.loads(Path(str(path)+".json").read_text())
    if (info["url"] != _hdri_url(info["asset"]) or info["license"] != "CC0"
            or path.stat().st_size > 12000000 or info["sha256"] != hashlib.sha256(path.read_bytes()).hexdigest()):
        raise ValueError("Invalid Poly Haven receipt")
    return str(path)
