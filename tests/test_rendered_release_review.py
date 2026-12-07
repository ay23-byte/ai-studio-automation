from pathlib import Path
from unittest.mock import patch

from core import rendered_release_review as reviewer
from tests.review_package_fixture import make_package


def test_claim_verdict_requires_a_linked_verbatim_passage(tmp_path):
    package = tmp_path / "package"
    quote = "The port opened its first railway terminal in 1975."
    make_package(package, mode="longform", research={
        "sources": [{"source_id": "S1", "url": "https://example.org/history"}],
        "claims": [{"claim_id": "C1", "text": quote, "source_ids": ["S1"]}]})
    claim_quote = [quote]

    def ask(clip, data):
        assert clip.read_bytes() == b"review clip"
        return {"scenes": {scene["scene_id"]: {**{name: {"status": "PASS", "observation": "fixture"}
                                                   for name in reviewer.CHECKS}, "quotes": {"S1": quote}}
                           for scene in data["scenes"]},
                "claims": {"C1": {"status": "PASS", "source_id": "S1", "quote": claim_quote[0]}}}

    def render(command, **kwargs):
        Path(command[-1]).write_bytes(b"review clip")

    with (patch.object(reviewer.contract, "probe_video", return_value={"duration_seconds": 4}),
          patch.object(reviewer.subprocess, "run", side_effect=render)):
        def evaluate():
            return reviewer.review_render(package, tmp_path / "receipt.json", ask=ask,
                                          fetch=lambda _: {"text": quote})
        assert set(evaluate()["passed"]) == set(reviewer.CHECKS)
        claim_quote[0] = "Invented words that do not appear on the publisher page."
        assert "facts" not in evaluate()["passed"]
