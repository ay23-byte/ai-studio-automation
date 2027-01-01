import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run
from core import review_contract as contract
from scripts import release_review_package as release
from tests.review_package_fixture import approve, fake_media, make_package


class PublishCommand(unittest.TestCase):
    def invoke(self, mode, *flags):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = make_package(root, mode)
            decisions = root / "decisions.json"
            decisions.write_text(json.dumps(approve(root)), encoding="utf-8")
            argv = ["run.py", "publish", "--mode", mode, "--package-dir", str(root),
                    "--decisions", str(decisions), "--video-sha256", manifest["video"]["sha256"], *flags]
            with fake_media(mode), patch("sys.argv", argv), self.assertRaises(SystemExit) as exit_status:
                run.main()
            return exit_status.exception.code

    @patch.object(release, "release_package")
    def test_offline_default(self, submit):
        for mode in contract.MODES:
            with self.subTest(mode=mode):
                self.assertEqual(self.invoke(mode), 0)
        submit.assert_not_called()

    @patch.object(release, "release_package", side_effect=release.ReleaseUnverified("ambiguous"))
    def test_ambiguous_upload_never_retries(self, submit):
        self.assertEqual(self.invoke("shortform", "--confirm-private-upload"), 3)
        submit.assert_called_once()
        self.assertFalse(submit.call_args.kwargs["automated"])

    @patch.object(release, "release_package")
    def test_tampered_hash(self, submit):
        self.assertEqual(self.invoke("longform", "--video-sha256", "0" * 64), 2)
        submit.assert_not_called()
