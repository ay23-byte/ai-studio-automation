from pathlib import Path
import json
from unittest.mock import patch

import pytest
from core import review_contract as contract
from scripts import release_review_package as release


@pytest.mark.parametrize("file, hint", [
    (None, "download"),
    ("run_report.json", "run_report.json"),
    ("production_manifest.json", "video.mp4"),
    ("video.mp4", "production_manifest.json"),
])
def test_missing_inputs_block_before_release(tmp_path: Path, file: str | None, hint: str) -> None:
    root = tmp_path / "artifacts"
    root.mkdir()
    if file:
        (root / file).write_text("untrusted text must stay out of the report")
    reports = tmp_path / "reports"
    with patch.object(release, "release_package") as upload:
        code = release.main(["--check-only", "--automated-review", "--artifact-root", str(root),
                             "--mode", "daily_news", "--build-commit", "a" * 40,
                             "--source-run-id", "42", "--report-dir", str(reports)])
        upload.assert_not_called()
    assert code == 2
    receipt = json.loads((reports / contract.RELEASE_REPORT_NAME).read_text())
    assert not receipt["allowed"]
    reason = receipt["blocking"][0]
    assert hint in reason.lower()
    assert "untrusted text" not in reason
