import json
import pytest
from src.studio_captions import estimate, write_estimate
from src.studio_quality import check_captions


def test_estimated_captions_have_bounded_nonoverlapping_timings(tmp_path):
    content=estimate("Waves propagate energy. The chart is illustrative.",4)
    path=tmp_path/"subs.srt"
    path.write_text(content,encoding="utf-8")
    assert check_captions(path,4)["status"]=="PASS"
    output=write_estimate("One simple sentence.",2,tmp_path/"review.srt")
    timing=json.loads(output.with_suffix(".timing.json").read_text())
    assert timing["word_aligned"] is False
    assert timing["review_status"]=="REVIEW_REQUIRED"


def test_extremely_dense_captions_are_refused():
    with pytest.raises(ValueError):
        estimate("word "*500,2)


def test_empty_and_invalid_durations_are_refused():
    with pytest.raises(ValueError):
        estimate("",10)
    with pytest.raises(ValueError):
        estimate("Hello",float("nan"))
