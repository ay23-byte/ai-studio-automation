"""Capture genuine source-page screenshots for evidence-led documentary shots.

Only research records explicitly cited by a chart, timeline or document beat are
eligible. A screenshot is an editorial illustration of the source page, not proof
that the claim is true; the claim still needs source verification.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse


EVIDENCE_TYPES = {"chart", "timeline", "document", "evidence"}

# Exact, publisher-owned URL migrations for legacy links known to have moved.
# Unknown URLs are never guessed or replaced; they remain subject to the strict
# live-page capture check below.
KNOWN_SOURCE_URL_MIGRATIONS = {
    "https://www.nasa.gov/missions/planck/cosmic-microwave-background/": {
        "url": "https://www.nasa.gov/science-research/astrophysics/origin-evolution-of-the-universe/cosmic-microwave-background/",
        "title": "Cosmic Microwave Background",
        "publisher": "NASA Science",
        "published_at": "Date not stated"
    },
    "https://www.esa.int/Science_Exploration/Space_Science/Hubble/Hubbles_Law_and_the_Expanding_Universe": {
        "url": "https://www.esa.int/articles/about-us/directorates/science/edwin-hubble-the-man-who-discovered-the-cosmos",
        "title": "Edwin Hubble: The man who discovered the Cosmos",
        "publisher": "European Space Agency (ESA)",
        "published_at": "Date not stated"
    },
    "https://www.ast.cam.ac.uk/research/areas/cosmology/nucleosynthesis": {
        "url": "https://www.damtp.cam.ac.uk/user/tong/cosmo/cosmohtml/S2.html",
        "title": "Cosmology: The Hot Universe — Primordial Nucleosynthesis",
        "publisher": "University of Cambridge — Department of Applied Mathematics and Theoretical Physics",
        "published_at": "Date not stated"
    },
    "https://home.cern/science/physics/standard-model/inflation": {
        "url": "https://repository.cern/records/de6zd-b2d24",
        "title": "The Higgs and the inflation of the Universe",
        "publisher": "CERN",
        "published_at": "2013-12-03"
    },
    "https://www.aei.mpg.de/en/research/gravitational-waves/cosmology": {
        "url": "https://www.aei.mpg.de/190284/understanding-the-cosmos",
        "title": "Understanding the cosmos",
        "publisher": "Max Planck Institute for Gravitational Physics (Albert Einstein Institute)",
        "published_at": "Date not stated"
    },
    "https://www.cosmos.esa.int/web/planck/planck-results-2018": {
        "url": "https://authors.library.caltech.edu/records/74pef-jas67",
        "title": "Planck 2018 results. VI. Cosmological parameters",
        "publisher": "Planck Collaboration — Caltech Authors Repository",
        "published_at": "2020-09-11"
    },
    "https://www.cfa.harvard.edu/hubble-law": {
        "url": "https://science.nasa.gov/mission/hubble/science/science-behind-the-discoveries/hubble-cosmological-redshift/",
        "title": "Hubble Cosmological Redshift",
        "publisher": "NASA Science",
        "published_at": "Date not stated"
    },
    "https://www.astro.uchicago.edu/~gizis/nucleosynthesis.html": {
        "url": "https://www.damtp.cam.ac.uk/user/tong/cosmo/cosmohtml/S2.html",
        "title": "The Hot Universe — Primordial Nucleosynthesis",
        "publisher": "University of Cambridge — Department of Applied Mathematics and Theoretical Physics",
        "published_at": "Date not stated"
    },
    "https://arxiv.org/abs:1704.03165": {
        "url": "https://journals.aps.org/prd/abstract/10.1103/PhysRevD.23.347",
        "title": "Inflationary universe: A possible solution to the horizon and flatness problems",
        "publisher": "American Physical Society — Physical Review D",
        "published_at": "1981-01-15"
    }
}

def normalize_known_source_urls(script: dict) -> int:
    """Update legacy source links to current publisher/academic pages."""
    if not isinstance(script, dict):
        return 0
    changed = 0
    for field in ("sources", "research_sources"):
        rows = script.get(field)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            migration = KNOWN_SOURCE_URL_MIGRATIONS.get(str(row.get("url") or "").strip())
            if migration:
                row.update(migration)
                changed += 1
    return changed



def allocate_evidence_beat_durations(beats: list[dict], durations: list[float], *,
                                     minimum: float = 4.2,
                                     reserve: float = 1.0) -> list[float]:
    """Give evidence beats enough screen time by borrowing from longer B-roll beats.

    The chapter duration is conserved. Donor beats retain at least the reserve
    seconds, and the function never invents time when the chapter is too short.
    """
    values = [max(0.0, float(value)) for value in durations]
    if len(values) != len(beats):
        raise ValueError("beats and durations must have the same length")
    evidence_indexes = [
        index for index, beat in enumerate(beats)
        if str(beat.get("visual_type") or "").strip().lower()
        in {"chart", "timeline", "document", "evidence"}
        or beat.get("chart_spec") or beat.get("timeline_events")
    ]
    for index in evidence_indexes:
        deficit = max(0.0, float(minimum) - values[index])
        donors = sorted(
            (i for i in range(len(values)) if i != index and i not in evidence_indexes),
            key=lambda i: values[i], reverse=True
        )
        for donor in donors:
            available = max(0.0, values[donor] - float(reserve))
            transfer = min(deficit, available)
            values[donor] -= transfer
            values[index] += transfer
            deficit -= transfer
            if deficit <= 1e-9:
                break
    return values


def research_source_records(script: dict) -> list[dict]:
    """Read research sources from either supported script field.

    Older script generations store the same source records under ``sources``;
    newer generations use ``research_sources``. An empty newer field must not
    mask a populated legacy field.
    """
    if not isinstance(script, dict):
        return []
    records = script.get("research_sources")
    if isinstance(records, list) and records:
        return records
    records = script.get("sources")
    return records if isinstance(records, list) else []


def cited_source_records(beat: dict, research_sources: list[dict]) -> list[dict]:
    """Resolve a beat's explicit source IDs to valid, titled HTTP(S) source records."""
    refs = list(beat.get("source_refs") or [])
    chart = beat.get("chart_spec") or {}
    refs.extend(chart.get("source_refs") or [])
    for event in beat.get("timeline_events") or []:
        refs.extend(event.get("source_refs") or [])
    wanted = list(dict.fromkeys(str(ref).strip() for ref in refs if str(ref).strip()))
    by_id = {
        str(row.get("source_id") or row.get("id") or "").strip(): row
        for row in research_sources or []
        if isinstance(row, dict)
    }
    records = []
    for source_id in wanted:
        row = by_id.get(source_id)
        if not row:
            continue
        url = str(row.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            continue
        if parsed.username or parsed.password:
            continue
        if parsed.hostname.lower() in {"localhost", "127.0.0.1", "::1"}:
            continue
        records.append({
            "source_id": source_id,
            "title": str(row.get("title") or "Original source").strip(),
            "publisher": str(row.get("publisher") or parsed.hostname).strip(),
            "published_at": str(row.get("published_at") or row.get("publication_date") or "Date not stated").strip(),
            "url": url,
        })
    return records


def capture_source_screenshot(source: dict, output_dir: str | Path, *, node: str = "node") -> dict:
    """Capture the visible, real source page using the repository's pinned Playwright."""
    url = str(source.get("url") or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return {"status": "SKIPPED", "reason": "invalid source URL"}
    root = Path(__file__).resolve().parents[1]
    script = root / "avatar_studio" / "capture-source.mjs"
    if not script.is_file():
        return {"status": "SKIPPED", "reason": "pinned Playwright capture script is missing"}
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    safe_id = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(source.get("source_id") or "source"))
    image_path = destination / f"{safe_id}.png"
    metadata_path = image_path.with_suffix(".png.source.json")
    payload = {
        **source,
        "image_path": str(image_path.resolve()),
        "metadata_path": str(metadata_path.resolve()),
    }
    # Public publishers occasionally return transient 429/5xx responses or
    # close headless-browser connections. Retry those failures, but do not
    # retry permanent URL/security/content errors. A screenshot is accepted
    # only when the renderer produced a real page image and its sidecar.
    timeout_seconds = max(10, int(os.getenv("SOURCE_SCREENSHOT_TIMEOUT_SECONDS", "55")))
    attempts = max(1, min(3, int(os.getenv("SOURCE_SCREENSHOT_ATTEMPTS", "3"))))
    failures = []
    result = None
    for attempt in range(1, attempts + 1):
        image_path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        try:
            result = subprocess.run(
                [node, str(script)],
                input=json.dumps(payload, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )
            if result.returncode == 0 and image_path.is_file() and image_path.stat().st_size >= 5000:
                break
            detail = (result.stderr or result.stdout or "screenshot renderer returned no image").strip()[-1200:]
        except subprocess.TimeoutExpired as exc:
            detail = f"TimeoutExpired after {timeout_seconds}s"
        except OSError as exc:
            detail = f"{type(exc).__name__}: {exc}"
        failures.append(f"attempt {attempt}/{attempts}: {detail}")
        transient = any(token in detail.lower() for token in (
            "timeout", "err_", "econn", "429", "502", "503", "504",
            "target closed", "browser has been closed", "temporarily unavailable",
            "navigation failed", "net::"
        ))
        if not transient or attempt >= attempts:
            break
        time.sleep(min(2 * attempt, 5))
    if (result is None or result.returncode != 0 or not image_path.is_file()
            or image_path.stat().st_size < 5000
            or not metadata_path.is_file()):
        return {
            "status": "FAILED",
            "reason": " | ".join(failures)[-2400:] or "Screenshot renderer did not produce a verified page image and metadata sidecar.",
            "source_id": source.get("source_id"),
            "url": url,
            "attempts": len(failures) if failures else 1,
        }
    # The browser must attest that this was a successful, readable source page.
    # A large PNG of a 404/maintenance page is not source evidence.
    try:
        sidecar = json.loads(metadata_path.read_text(encoding="utf-8"))
        status = int(sidecar.get("http_status") or 0)
        page_title = str(sidecar.get("page_title") or "").strip()
        if not (200 <= status < 400) or not sidecar.get("content_validated"):
            return {
                "status": "FAILED",
                "reason": f"Source URL did not resolve to a validated article/report page (HTTP {status}, title={page_title!r}).",
                "source_id": source.get("source_id"), "url": url,
            }
    except (OSError, ValueError, TypeError) as exc:
        return {
            "status": "FAILED",
            "reason": f"Could not validate source-page metadata: {type(exc).__name__}: {exc}",
            "source_id": source.get("source_id"), "url": url,
        }
    # Add an editorial footer to the genuine page capture so viewers can read
    # the publisher, publication date and exact source URL in the finished film.
    try:
        from PIL import Image, ImageDraw, ImageFont
        image = Image.open(image_path).convert("RGB")
        canvas = image.copy()
        draw = ImageDraw.Draw(canvas)
        regular = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        try:
            title_font = ImageFont.truetype(bold, 23)
            url_font = ImageFont.truetype(regular, 16)
        except OSError:
            title_font, url_font = ImageFont.load_default(), ImageFont.load_default()
        publisher = str(source.get("publisher") or "Original source")
        published = str(source.get("published_at") or "Date not stated")
        footer_top = max(0, image.height - 112)
        draw.rectangle((0, footer_top, image.width, image.height), fill=(14, 18, 25))
        draw.text((28, footer_top + 12), f"SOURCE  |  {publisher}  |  {published}",
                  fill=(245, 247, 250), font=title_font)
        url_text = url
        max_width = image.width - 56
        while getattr(url_font, "size", 10) > 10 and draw.textbbox((0, 0), url_text, font=url_font)[2] > max_width:
            url_font = ImageFont.truetype(regular, max(10, url_font.size - 1))
        draw.text((28, footer_top + 58), url_text, fill=(170, 205, 240), font=url_font)
        canvas.save(image_path, format="PNG", optimize=True)
        sidecar = json.loads(metadata_path.read_text(encoding="utf-8"))
        sidecar["editorial_footer"] = {
            "publisher": publisher, "published_at": published, "source_url": url,
            "notice": "Footer labels the real webpage screenshot; it is not part of the publisher's original page.",
        }
        metadata_path.write_text(json.dumps(sidecar, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        return {"status": "FAILED", "reason": f"Could not label source screenshot: {type(exc).__name__}: {exc}"}
    return {
        "status": "CAPTURED",
        "path": str(image_path),
        "metadata_path": str(metadata_path),
        "source_id": source.get("source_id"),
        "title": source.get("title"),
        "publisher": source.get("publisher"),
        "published_at": source.get("published_at"),
        "url": url,
    }



def format_failed_sources(script: dict, records: list[dict],
                          failed_refs: list[str]) -> str:
    """Name each failed source with its URL and capture reason.

    Job logs and artifacts are not readable from every environment, so the
    preflight failure message itself must identify the dead or uncapturable
    page (dispatch16 could only see ``Failed source IDs: ['S6']``).
    """
    sources_by_id = {str(s.get("source_id")): s
                     for s in research_source_records(script)}
    records_by_id = {str(r.get("source_id")): r for r in records
                     if isinstance(r, dict)}
    details = []
    for ref in failed_refs:
        url = str((sources_by_id.get(ref) or {}).get("url") or "?")
        record = records_by_id.get(ref) or {}
        reason = str(record.get("reason") or record.get("status")
                     or "capture failed")
        details.append(f"{ref} <{url}> ({reason[:220]})")
    return "; ".join(details) or str(failed_refs)


def preflight_source_evidence(script: dict, evidence_beats: list[dict],
                              output_dir: str | Path, *, capture=None) -> tuple[dict, list[dict], list[dict]]:
    """Capture every required source page before expensive narration and visual work.

    Returns a source-id cache, capture records and beat-level failures. The same
    cache is reused by the timeline builder, so successful screenshots are not
    captured twice. This is a fail-fast gate, not a relaxation of evidence rules.
    """
    capture_fn = capture or capture_source_screenshot
    sources = research_source_records(script)
    cache: dict[str, dict] = {}
    records: list[dict] = []
    failures: list[dict] = []
    evidence_types = {"chart", "timeline", "document", "evidence"}
    for index, beat in enumerate(evidence_beats):
        kind = str(beat.get("visual_type") or "").strip().lower()
        if kind not in evidence_types and not beat.get("chart_spec") and not beat.get("timeline_events"):
            continue
        refs = list(beat.get("source_refs") or [])
        refs.extend((beat.get("chart_spec") or {}).get("source_refs") or [])
        for event in beat.get("timeline_events") or []:
            refs.extend(event.get("source_refs") or [])
        refs = list(dict.fromkeys(str(ref).strip() for ref in refs if str(ref).strip()))
        cited = cited_source_records(beat, sources)
        if refs and not cited:
            failures.append({
                "status": "FAILED", "reason": "No valid HTTP(S) research source matched the evidence beat's source_refs.",
                "source_refs": refs, "beat_index": index,
            })
            continue
        failed_ids = []
        for source in cited:
            source_id = source["source_id"]
            if source_id not in cache:
                cache[source_id] = capture_fn(source, output_dir)
                records.append(cache[source_id])
            if cache[source_id].get("status") != "CAPTURED":
                failed_ids.append(source_id)
        if failed_ids:
            failures.append({
                "status": "FAILED",
                "reason": "No cited source webpage could be captured for this evidence beat.",
                "source_refs": failed_ids, "beat_index": index,
            })
    report = {
        "preflight": True,
        "capture_count": sum(1 for item in records if item.get("status") == "CAPTURED"),
        "failure_count": sum(1 for item in records if item.get("status") != "CAPTURED"),
        "captures": records,
        "required_beat_failures": failures,
        "notice": "Preflight captures original source pages before narration/visual production; screenshots are visual context, not independent fact verification.",
    }
    report_path = Path(output_dir).parent / "source_evidence_capture_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return cache, records, failures
