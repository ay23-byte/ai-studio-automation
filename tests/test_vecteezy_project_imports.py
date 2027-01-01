"""Actual local media through the shared production fetch_clip route."""
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from core import footage_sources
from core.images import fetch_clip
from core.footage_licence import classify_licence


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg required")
    path = tmp_path_factory.mktemp("motion") / "original.mp4"
    # Generated fixture, never represented as actual Vecteezy media.
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=1280x720:rate=24:duration=4",
                    "-an", "-c:v", "libx264", "-preset", "ultrafast", str(path)],
                   check=True, timeout=90)
    return path


@pytest.fixture
def setup(tmp_path, monkeypatch, sample):
    path = tmp_path / "download.mp4"
    shutil.copyfile(sample, path)
    record = dict(provider="vecteezy", path=path.name, asset_id="test-fixture",
                  title="ocean waves rolling", description="ocean waves rolling across water",
                  tags=["ocean", "waves", "water"], creator="synthetic test",
                  source_url="https://www.vecteezy.com/video/test-fixture",
                  license_reference="test-only—not real Vecteezy", reviewer="test",
                  licence="Vecteezy Free License", rights_reviewed=True,
                  commercial_use_allowed=True, modification_allowed=True,
                  attribution_required=True, attribution="Test-only Vecteezy credit",
                  free_license_confirmed=True, project_usage_confirmed=True,
                  editorial_only=False, ai_generated=False, date_downloaded=date.today().isoformat(),
                  sha256=sha256(path.read_bytes()).hexdigest())
    manifest = tmp_path / "project.json"

    def write(**changes):
        manifest.write_text(json.dumps({"project_id": "demo", "assets": [{**record, **changes}]}))
    write()
    monkeypatch.setenv("VECTEEZY_PROJECT_ID", "demo")
    monkeypatch.setenv("VECTEEZY_PROJECT_MANIFEST", str(manifest))
    monkeypatch.setattr(footage_sources, "archive_providers", lambda _: [])
    monkeypatch.setattr("core.images.stock_providers", lambda *_: [])
    monkeypatch.setattr(footage_sources, "LOCAL_LIBRARY_DIRS", ())
    monkeypatch.setattr("core.config.GEMINI_API_KEY", "")
    return path, write, manifest


def test_real_media_selected_and_hash_bound(setup, tmp_path):
    src, _, _ = setup
    target = tmp_path / "scene.mp4"
    used = set()
    assert fetch_clip(["ocean waves"], target, used, scene_prompt="ocean waves rolling")
    assert target.read_bytes() == src.read_bytes()
    meta = json.loads(target.with_suffix(".mp4.source.json").read_text())
    assert classify_licence(meta)["state"] == "eligible_with_attribution"
    assert meta["project_id"] == "demo" and meta["validation"]["ok"]
    assert meta["attribution_text"].startswith("Test-only")
    from core.review_packaging import describe_asset
    from core.review_contract import rights_evidence_problems
    provenance, rights = describe_asset(meta)
    asset = {"asset_id": "scene", "sha256": meta["media_sha256"], "provenance": provenance, "rights": rights}
    assert not rights_evidence_problems(asset)
    assert rights_evidence_problems({**asset, "sha256": "0" * 64})
    assert rights_evidence_problems({**asset, "rights": {**rights, "project_usage_confirmed": False}})
    assert not fetch_clip(["ocean waves"], tmp_path / "repeat.mp4", used, scene_prompt="ocean waves rolling")
    assert not fetch_clip(["semiconductor cleanroom"], tmp_path / "irrelevant.mp4", set(),
                          scene_prompt="semiconductor fabrication cleanroom")


@pytest.mark.parametrize("changes", [
    {"attribution_required": False}, {"free_license_confirmed": False},
    {"editorial_only": True}, {"project_usage_confirmed": False},
    {"licence": "Public Domain"}, {"sha256": "0" * 64},
    {"date_downloaded": (date.today() - timedelta(days=31)).isoformat()},
])
def test_bad_receipts_rejected(setup, tmp_path, changes):
    _, write, _ = setup
    write(**changes)
    assert not fetch_clip(["ocean waves"], tmp_path / "reject.mp4", set(), scene_prompt="ocean waves rolling")


def test_other_project_and_archival_request_never_use_stock(setup, tmp_path, monkeypatch):
    assert not fetch_clip(["ocean waves"], tmp_path / "archive.mp4", set(),
                          scene_prompt="genuine archival footage of ocean waves rolling")
    monkeypatch.setenv("VECTEEZY_PROJECT_ID", "other")
    assert not fetch_clip(["ocean waves"], tmp_path / "wrong.mp4", set(), scene_prompt="ocean waves rolling")


def test_tampered_file_after_search_not_selected(setup, tmp_path):
    from core.vecteezy_imports import configured_provider
    from core.footage_report import current_report
    source, _, _ = setup
    provider, copy = configured_provider(current_report())
    url, meta = provider.search("ocean waves")[0]
    source.write_bytes(b"tampered")
    assert not copy(url, tmp_path / "tamper.mp4", meta)
    assert not (tmp_path / "tamper.mp4").exists()


@pytest.mark.parametrize("provider", ["pexels", "esa", "noaa", "usgs", "smithsonian"])
def test_reviewed_local_broll(provider, setup, tmp_path, monkeypatch):
    from core.project_media import SOURCES
    from core.review_packaging import describe_asset
    from core.review_contract import rights_evidence_problems
    src, write, manifest = setup
    monkeypatch.delenv("VECTEEZY_PROJECT_MANIFEST")
    monkeypatch.setenv("STUDIO_MEDIA_PROJECT", "demo")
    monkeypatch.setenv("STUDIO_MEDIA_MANIFEST", str(manifest))
    name, domain, label, terms = SOURCES[provider]
    fields = dict(provider=provider, source_url=f"https://www.{domain}/video/test-fixture/",
                  licence=label, licence_url=terms or f"https://www.{domain}/rights/",
                  written_permission_ref="test only", third_party_rights_flag=False,
                  federal_work_confirmed=True, releases_checked=True, attribution="fixture credit")
    target = tmp_path / "scene.mp4"
    write(**fields)
    assert fetch_clip(["ocean waves"], target, set(), scene_prompt="ocean waves rolling")
    assert target.read_bytes() == src.read_bytes()
    meta = json.loads(target.with_suffix(".mp4.source.json").read_text())
    assert meta["provider"] == name
    assert classify_licence(meta)["state"] == "eligible_with_attribution"
    provenance, rights = describe_asset(meta)
    asset = dict(asset_id="scene", sha256=meta["media_sha256"], provenance=provenance, rights=rights)
    assert not rights_evidence_problems(asset)
    assert rights_evidence_problems({**asset, "sha256": "0"*64})
    for invalid in [dict(third_party_rights_flag=True), dict(releases_checked=False),
                    dict(source_url="https://example.org/video/1"), dict(sha256="0"*64),
                    dict(written_permission_ref=None, federal_work_confirmed=False, licence="unknown")]:
        write(**{**fields, **invalid})
        assert not fetch_clip(["ocean waves"], tmp_path / "bad.mp4", set(), scene_prompt="ocean waves rolling")
