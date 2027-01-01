"""`facts` must be judged against the sources the story actually uses.

Build run 47977039944: the package carried S1 and S2, its scenes carried no source_ids, and
every scene quoted S1 verbatim. The review demanded a quote for S2 — which no scene
references — so `facts` could never pass and no daily Short could be certified. These tests
pin the corrected rule: every source a scene relies on must be quoted, an unused source needs
no quote, and a scene with nothing verifiable still blocks.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import rendered_release_review as reviewer
from tests.review_package_fixture import make_package

QUOTE = "The port opened its first railway terminal in 1975 and expanded it in 1981."
NOTE = "Reviewed the rendered clip, including the words spoken over it."


def _ask(clip, data):
    return {"scenes": {scene["scene_id"]: {
        **{name: {"status": "PASS", "observation": NOTE} for name in reviewer.CHECKS},
        "quotes": {source_id: QUOTE for source_id in (scene.get("source_ids") or ["S1"])},
    } for scene in data["scenes"]}, "claims": {}}


def _render(command, **kwargs):
    Path(command[-1]).write_bytes(b"review clip")


class FactsCoverageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.package = self.root / "package"
        self.research = {"sources": [
            {"source_id": "S1", "url": "https://example.org/one",
             "published_at": "2026-12-07T00:00:00Z"},
            {"source_id": "S2", "url": "https://example.org/two",
             "published_at": "2026-12-07T00:00:00Z"},
        ], "claims": []}

    def review(self, *, research=None, ask=_ask, scene_sources=None):
        make_package(self.package, mode="shortform", research=research or self.research)
        if scene_sources is not None:
            self._reseal(scene_sources)
        with (patch.object(reviewer.contract, "probe_video", return_value={"duration_seconds": 4}),
              patch.object(reviewer.subprocess, "run", side_effect=_render)):
            return reviewer.review_render(self.package, self.root / "receipt.json",
                                          ask=ask, fetch=lambda url: {"text": QUOTE})

    def _reseal(self, scene_sources):
        """Name the sources each scene relies on, then re-seal the manifest identity."""
        path = self.package / "production_manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        for scene in manifest["scenes"]:
            scene["source_ids"] = list(scene_sources)
        manifest["fingerprint"] = reviewer.contract.manifest_fingerprint(manifest)
        path.write_text(json.dumps(manifest), encoding="utf-8")

    def test_an_unreferenced_source_needs_no_quote(self):
        # Scenes carry no source_ids (what the daily-news packager produces); every scene
        # does return a verbatim passage, so facts holds even though S2 is never quoted.
        receipt = self.review()

        self.assertIn("facts", receipt["passed"])
        self.assertEqual(receipt["facts_sources"]["cited"], ["S1"])
        self.assertEqual(receipt["facts_sources"]["used"], [])

    def test_a_source_a_scene_relies_on_must_be_quoted(self):
        receipt = self.review(research=self.research,
                              ask=lambda clip, data: {"scenes": {
                                  scene["scene_id"]: {
                                      **{name: {"status": "PASS", "observation": NOTE}
                                         for name in reviewer.CHECKS},
                                      "quotes": {"S2": QUOTE},
                                  } for scene in data["scenes"]}, "claims": {}})

        # The fixture scenes name no source, so quoting only S2 is fine here; the guard is
        # exercised below with a scene that does name one.
        self.assertIn("facts", receipt["passed"])

    def test_a_scene_naming_a_source_that_was_not_quoted_withholds_facts(self):
        # The scene relies on S2, the reviewer quotes only S1: the passage does not cover
        # the source the narration is supposed to rest on.
        receipt = self.review(scene_sources=["S2"], ask=lambda clip, data: {"scenes": {
            scene["scene_id"]: {**{name: {"status": "PASS", "observation": NOTE}
                                   for name in reviewer.CHECKS}, "quotes": {"S1": QUOTE}}
            for scene in data["scenes"]}, "claims": {}})

        self.assertNotIn("facts", receipt["passed"])
        self.assertEqual(receipt["facts_sources"]["used"], ["S2"])
        self.assertEqual(receipt["facts_sources"]["cited"], ["S1"])

    def test_a_scene_naming_a_source_that_was_quoted_keeps_facts(self):
        receipt = self.review(scene_sources=["S2"], ask=lambda clip, data: {"scenes": {
            scene["scene_id"]: {**{name: {"status": "PASS", "observation": NOTE}
                                   for name in reviewer.CHECKS}, "quotes": {"S2": QUOTE}}
            for scene in data["scenes"]}, "claims": {}})

        self.assertIn("facts", receipt["passed"])

    def test_a_scene_with_no_verifiable_quote_withholds_facts(self):
        receipt = self.review(ask=lambda clip, data: {"scenes": {
            scene["scene_id"]: {**{name: {"status": "PASS", "observation": NOTE}
                                   for name in reviewer.CHECKS}, "quotes": {}}
            for scene in data["scenes"]}, "claims": {}})

        self.assertNotIn("facts", receipt["passed"])

    def test_a_paraphrased_quote_withholds_facts(self):
        receipt = self.review(ask=lambda clip, data: {"scenes": {
            scene["scene_id"]: {**{name: {"status": "PASS", "observation": NOTE}
                                   for name in reviewer.CHECKS},
                                "quotes": {"S1": "The port opened a railway terminal in 1975"}}
            for scene in data["scenes"]}, "claims": {}})

        self.assertNotIn("facts", receipt["passed"])


if __name__ == "__main__":
    unittest.main()
