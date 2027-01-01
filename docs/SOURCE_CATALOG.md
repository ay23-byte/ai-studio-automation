# Documentary sources

Use the repository root and its normal Python environment. No new Python dependencies or paid service are required. Source access, factual verification and permission to use footage are separate checks. Keep local receipts and credentials out of Git.

## Research

Set the optional Actions repository variable or local environment variable `STUDIO_RESEARCH_CATALOGS` to a comma-separated subset of `arxiv,crossref,openalex,esa,noaa,usgs,smithsonian`. Leave it empty for the original pipeline. Enabling a catalog sends the topic to the corresponding search service or filters a public feed locally. New leads enter the documentary's existing page and claim checks. An inaccessible article, an abstract or a DOI alone cannot establish a claim. Check the published version, corrections, and independent corroboration of preprints. Rights to figures and full text require separate review.

```sh
python -m scripts.source_assets search "lunar phases" crossref,openalex,arxiv
python -m scripts.source_assets search "Mercury" esa
python -m scripts.source_assets search "coral" noaa
python -m scripts.source_assets search "earthquake" usgs
python -m scripts.source_assets search "moon" smithsonian
```

| Source | Scope and limits |
|---|---|
| [arXiv](https://info.arxiv.org/help/api/tou.html) | Atom metadata. Preprints are labelled. Requests are spaced within the process. |
| [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) | Title search and DOI links. |
| [OpenAlex](https://docs.openalex.org/) | Public works search. Skips records marked retracted. Anonymous availability is quota-dependent. |
| [ESA](https://www.esa.int/rss/science.rss) | Current science feed filtered by title. Multimedia needs its own receipt. |
| [NOAA](https://oceanexplorer.noaa.gov/) | Ocean Exploration search. |
| [USGS](https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php) | Significant earthquakes in the past month. Other topics use ScienceBase, which returned HTTP 403 during testing. |
| [Smithsonian](https://www.si.edu/openaccess/devtools) | Public DEMO_KEY for a smoke test. For regular local use set SMITHSONIAN_API_KEY. Actions has no dedicated key binding for this catalog. |

Provider failures leave other catalogs available. Search results can be irrelevant even when titles match. No automatic downloading of papers, photos, soundtracks or clips from search results.

## Silent local B-roll, including Pexels without an API key

Obtain a permitted clip directly from its source. Review the exact item, intended use, third-party material and releases. Keep evidence privately. Prepare a silent HD copy where permitted and hash that final file with `sha256sum ocean.mp4`. Put it beside a JSON manifest. Set `STUDIO_MEDIA_MANIFEST` to the absolute manifest path and `STUDIO_MEDIA_PROJECT` to its project_id for the production process. A hosted runner needs access to those same private files. No automatic transfer is configured.

Example template with deliberately invalid placeholders. Set the flags only after review.

```json
{
  "project_id": "ocean-episode",
  "assets": [{
    "provider": "pexels", "path": "ocean.mp4",
    "asset_id": "REPLACE", "title": "Ocean waves rolling", "tags": ["ocean","waves"],
    "creator": "REPLACE", "source_url": "https://www.pexels.com/video/REPLACE/",
    "licence": "Pexels License", "license_reference": "REPLACE with private receipt ID",
    "date_downloaded": "YYYY-MM-DD", "reviewer": "REPLACE", "sha256": "REPLACE",
    "attribution_required": true, "attribution": "REPLACE with exact credit",
    "rights_reviewed": true, "commercial_use_allowed": true, "modification_allowed": true,
    "project_usage_confirmed": true, "free_license_confirmed": true, "releases_checked": true,
    "ai_generated": false, "editorial_only": false, "third_party_rights_flag": false
  }]
}
```

| Provider | Exact licence label and project requirements |
|---|---|
| [pexels](https://www.pexels.com/license/) | Pexels License. Use the individual video page. No scraping, key or API fallback. |
| [esa](https://www.esa.int/Terms_and_Conditions) | ESA written permission. Supply written_permission_ref and an official licence_url covering this project. |
| [noaa](https://www.noaa.gov/disclaimer) | US public domain. Require federal_work_confirmed true and official licence_url. Exclude third-party material. |
| [usgs](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits) | US public domain. Same federal authorship and rights evidence requirements. |
| [smithsonian](https://www.si.edu/openaccess/faq) | CC0. Only items explicitly designated CC0. |

The studio requires credits even when optional under the underlying terms. The manifest is a reviewer's attestation. Hash checks bind that attestation to the selected file. Local footage is eligible for illustrative shots only. Archival evidence follows the existing archive route.

## Data graphics

```sh
python -m scripts.source_assets worldbank SP.POP.TOTL IND 2018 2022 S1
python -m scripts.source_assets owid life-expectancy IND 2018 2022 S2 "Life expectancy"
```

Use the actual source ID from your verified script. Check country, units, years, producer and permissions under [World Bank dataset terms](https://www.worldbank.org/en/about/legal/terms-of-use-for-datasets) or [OWID reuse guidance](https://ourworldindata.org/how-to-use-our-world-in-data). Keep the source record and original producer citation in the review packet and credits. The CLI produces a candidate chart_spec for the existing chart renderer. Copy it to the matching visual with the same source_refs after review. No automatic script edits or rights approval. Use one annual metric, 2–12 consecutive observations, no interpolation. OWID requires a single metric CSV under 12 MB.

## Maps and lighting

[Native Natural Earth coastlines](https://www.naturalearthdata.com/about/terms-of-use/) and named places remain bundled. To add one missing named location, run `python -m scripts.source_assets osm 240109189 > node.json` and set STUDIO_OSM_NODE to the absolute JSON path. Use the intended node ID and verify its name and location. Bundled exact names win. Maps using that node carry [OpenStreetMap attribution](https://www.openstreetmap.org/copyright). Retain that attribution on export and follow ODbL terms for any database redistribution. No tile downloads or bulk geocoding.

Run `python -m scripts.source_assets polyhaven kiara_1_dawn dawn.hdr` to stage a [Poly Haven CC0](https://polyhaven.com/license) 1K environment. Keep dawn.hdr.json beside it and set STUDIO_POLYHAVEN_HDRI to the absolute HDR path for Blender turbine or volcano shots. The importer verifies provider size and checksum. Blender checks the receipt digest again. Use a fresh output directory after changing any inputs.
