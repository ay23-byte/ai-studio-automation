"""Simulate a storage fault after remote acceptance without contacting YouTube."""
import json
from pathlib import Path
from unittest.mock import patch

from core import review_contract as contract
from scripts.release_review_package import ReleaseBlocked, ReleaseUnverified
from tests.review_package_fixture import FakeUploader
from tests.test_unified_review_release import _Release


class PostUploadStorageTests(_Release):
    def check_fault(self, target: str) -> None:
        write = contract.write_json
        remote = FakeUploader()

        def fail_after_insert(path: Path, payload: dict) -> None:
            if remote.uploads and Path(path).name == target:
                raise OSError("simulated disk error")
            write(path, payload)

        with patch.object(contract, "write_json", side_effect=fail_after_insert):
            with self.assertRaises(ReleaseUnverified):
                self.release(uploader=remote)
        self.assertEqual(len(remote.uploads), 1)
        intent = json.loads((self.root / "upload_intent.json").read_text())
        self.assertEqual(intent["status"], "bookkeeping_pending")
        self.assertTrue(intent["youtube_id"])
        self.assertEqual(self.report()["outcome"], "uploaded_state_incomplete")
        with self.assertRaises(ReleaseBlocked):
            self.release(uploader=remote)
        self.assertEqual(len(remote.uploads), 1)

    def test_manifest_cannot_be_saved(self) -> None:
        self.check_fault(contract.MANIFEST_NAME)

    def test_receipt_cannot_be_saved(self) -> None:
        self.check_fault("youtube-upload-result.json")
