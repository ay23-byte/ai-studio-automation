import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from core import presenter


class PresenterGrantTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.asset = Path(temp.name) / "portrait.png"
        self.asset.write_bytes(b"portrait")
        self.record = self.asset.with_suffix(".png.rights.json")
        self.grant = dict(sha256=hashlib.sha256(b"portrait").hexdigest(),
                          source="studio", licence="owned", credit="studio",
                          decision="ALLOW", modes=["still_cpu"])

    def test_missing_or_uncertain_permission(self):
        with self.assertRaises(ValueError):
            presenter.require_grant(self.asset, "still_cpu")
        for change in (dict(credit=" "), dict(decision="REVIEW"), dict(licence="unknown"),
                       dict(modes="still_cpu"), dict(modes=["sadtalker"])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.record.write_text(json.dumps(self.grant | change))
                presenter.require_grant(self.asset, "still_cpu")

    def test_permission_bound_to_bytes(self):
        self.record.write_text(json.dumps(self.grant))
        self.assertEqual(presenter.require_grant(self.asset, "still_cpu"), self.grant)
        self.asset.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            presenter.require_grant(self.asset, "still_cpu")

    @patch("core.presenter.subprocess.run")
    def test_unavailable_cuda_worker(self, run):
        run.return_value.returncode = 1
        with self.assertRaisesRegex(RuntimeError, "CUDA"):
            presenter.require_cuda("worker-python")
        self.assertEqual(run.call_args.args[0][:2], ["worker-python", "-c"])
        self.assertGreater(run.call_args.kwargs["timeout"], 0)
