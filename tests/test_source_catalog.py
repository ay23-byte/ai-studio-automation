import hashlib
import json

import pytest

from core import source_catalog as cat, source_assets as assets


def test_discovery_is_optional_and_deduplicates(monkeypatch, capsys):
    def fetch(url, *args, **kwargs):
        if "crossref" in url:
            return b'{"message":{"items":[{"title":["Moon"],"DOI":"10.1234/Moon"}]}}'
        if "openalex" in url:
            return b'{"results":[{"title":"Moon","doi":"https://doi.org/10.1234/moon"}]}'
        raise ValueError("secret-provider-query")
    monkeypatch.setattr(cat, "fetch", fetch)
    assert cat.discover("Moon", [""]) == []
    rows = cat.discover("Moon", ["noaa", "openalex", "crossref"])
    assert [r["url"] for r in rows] == ["https://doi.org/10.1234/moon"]
    assert "secret-provider-query" not in capsys.readouterr().err
    with pytest.raises(ValueError):
        cat.discover("Moon", ["http://other.invalid"])


@pytest.mark.parametrize("name,body", [
    ("arxiv", b"<feed><entry><title>Moon</title><id>http://arxiv.org/abs/2401.12345</id></entry></feed>"),
    ("esa", b"<rss><item><title>Moon</title><link>https://www.esa.int/moon</link></item></rss>"),
    ("usgs", b'{"features":[{"properties":{"title":"Moon","url":"https://earthquake.usgs.gov/a"}}]}'),
    ("smithsonian", b'{"response":{"rows":[{"title":"Moon","content":{"descriptiveNonRepeating":{"record_link":"https://www.si.edu/a"}}}]}}'),
    ("noaa", b'[{"title":"Moon","url":"https://ocean.noaa.gov/moon"},{"title":"Moon","url":"https://noaa.gov.example.com/a"}]'),
])
def test_official_hosts(name, body, monkeypatch):
    monkeypatch.setattr(cat, "fetch", lambda *a, **k: body)
    rows = cat.search(name, "Moon earthquake")
    assert len(rows) == 1 and rows[0]["url"].startswith("https://")
    with pytest.raises(ValueError):
        cat._xml(b"<!DOCTYPE test><test/>")


def test_exact_series_and_render(monkeypatch):
    from core.graphic_scenes import _chart
    rows = [dict(indicator=dict(id="TEST", value="Example"), countryiso3code="IND",
                 unit="km", date=str(y), value=y-2000) for y in (2022, 2021)]
    monkeypatch.setattr(cat, "fetch", lambda url: json.dumps([dict(pages=1, sourceid="2", lastupdated="today"), rows]))
    args = ("worldbank", "TEST", "IND", 2021, 2022, None, "S2")
    chart = assets.series(*args)["chart_spec"]
    assert chart["values"] == [21, 22]
    assert _chart(chart, 1, size=(640, 360)).size == (640, 360)
    rows.pop()
    with pytest.raises(ValueError):
        assets.series(*args)


def test_owid_citation_and_invalid_numbers(monkeypatch):
    csv = b'Entity,Code,Year,Height\nIndia,IND,2020,10\nIndia,IND,2021,20\n'
    monkeypatch.setattr(cat, "fetch", lambda url, **k: csv if url.endswith(".csv") else
                        b'{"chart":{"citation":"Producer"},"columns":{"height":{"unit":"m"}}}')
    args = ("owid", "test", "IND", 2020, 2021, "Height", "S2")
    report = assets.series(*args)
    assert report["source"]["citation"] == "Producer" and report["source"]["rights_review_required"]
    csv = csv.replace(b",20\n", b",NaN\n")
    with pytest.raises(ValueError):
        assets.series(*args)


def test_osm_exact_match_and_bounds(tmp_path, monkeypatch):
    from core.map_scene import resolve_place
    node = dict(type="node", id=7, lat=31, lon=76, tags={"name": "StudioFixtureHill"})
    doc = dict(elements=[node], license="https://opendatacommons.org/licenses/odbl/1-0/")
    path = tmp_path/"place.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("STUDIO_OSM_NODE", str(path))
    assert resolve_place("StudioFixtureHill")["osm_id"] == 7
    assert not resolve_place("Paris").get("osm_id")
    node["lon"] = 181
    with pytest.raises(ValueError):
        assets.osm_place(doc)


def test_polyhaven_checksum(tmp_path, monkeypatch):
    data = b"#?RADIANCE\nfixture"
    info = dict(url=assets._hdri_url("test"), size=len(data),
                md5=hashlib.md5(data, usedforsecurity=False).hexdigest())
    monkeypatch.setattr(cat, "fetch", lambda url, **k: data if url.endswith(".hdr")
                        else json.dumps({"hdri":{"1k":{"hdr":info}}}))
    path = tmp_path/"test.hdr"
    assets.lighting("test", path)
    assert assets.verified_light(path) == str(path)
    path.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        assets.verified_light(path)
