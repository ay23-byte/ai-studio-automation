import json
from unittest.mock import Mock, patch

from PIL import Image

from core.smithsonian_images import fetch_smithsonian_image
from core.archival_images import fetch_archival_image


def result(access="CC0", url="https://ids.si.edu/ids/deliveryService?id=example"):
    return {"response": {"rows": [{"id": "record1", "title": "Apollo spacecraft", "unitCode": "NASM",
        "content": {"descriptiveNonRepeating": {"record_link": "https://airandspace.si.edu/collection/example",
            "online_media": {"media": [{"type": "Images", "usage": {"access": access}, "content": url}]}}}}]}}


def test_no_key_means_no_request(monkeypatch, tmp_path):
    monkeypatch.delenv("SMITHSONIAN_API_KEY", raising=False)
    with patch("core.smithsonian_images.requests.get") as get:
        assert not fetch_smithsonian_image("Apollo spacecraft", tmp_path / "asset.jpg")
        get.assert_not_called()


def test_missing_media_rights_and_non_smithsonian_media_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("SMITHSONIAN_API_KEY", "test-only")
    for payload in (result("Not determined"), result("CC0", "https://unrelated.example/media")):
        with (patch("core.smithsonian_images.requests.get", return_value=Mock(status_code=200, json=lambda: payload)),
              patch("core.downloads.fetch") as download):
            assert not fetch_smithsonian_image("Apollo spacecraft", tmp_path / "asset.jpg")
            download.assert_not_called()


def test_media_level_cc0_writes_licensed_sidecar_and_deduplicates(monkeypatch, tmp_path):
    monkeypatch.setenv("SMITHSONIAN_API_KEY", "test-only")
    def fetch(_url, path, **_kwargs):
        Image.new("RGB", (800, 600), "blue").save(path, format="JPEG")
    target = tmp_path / "asset.jpg"
    used = set()
    with (patch("core.smithsonian_images.requests.get", return_value=Mock(status_code=200, json=result)),
          patch("core.downloads.fetch", side_effect=fetch) as download):
        assert fetch_smithsonian_image("Apollo spacecraft", target, used)
        assert not fetch_smithsonian_image("Apollo spacecraft", tmp_path / "second.jpg", used)
        download.assert_called_once()
    metadata = json.loads(target.with_suffix(".jpg.source.json").read_text())
    assert metadata["licence"] == "CC0 1.0"
    assert metadata["human_rights_review_required"]
    assert metadata["archival_authenticity_status"] == "pending_human_verification"
    assert metadata["asset_id"] in used


def test_archival_route_calls_smithsonian_after_other_providers_miss(tmp_path):
    with (patch("core.archival_images._search", return_value=[]),
          patch("core.openverse_images.fetch_openverse_image", return_value=False),
          patch("core.smithsonian_images.fetch_smithsonian_image", return_value=True) as smithsonian):
        assert fetch_archival_image("Apollo spacecraft", tmp_path / "asset.jpg")
        smithsonian.assert_called_once()
