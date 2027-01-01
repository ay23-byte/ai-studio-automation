import json
from unittest.mock import patch
import pytest
from src import code_video_docuframe as d

def test_approval_required(tmp_path):
    with patch.object(d,"command") as run:
        with pytest.raises(ValueError):
            d.finish(tmp_path)
        run.assert_not_called()

def test_prepare(tmp_path):
    def fake(*args,**kwargs):
        if args[0]=="new":
            args[1].mkdir()
            # The pinned upstream default new template preloads photo references
            # from its own historical fixture, unrelated to the new subject.
            (args[1]/"photos.json").write_text('{"photos":[{"id":"P01","commons":"unrelated"}]}')
    with patch.object(d,"command",side_effect=fake) as run:
        p=d.prepare(tmp_path,"film",{"facts":[]},
                    {"title":"Example","takes":[{"take":"T01",
                     "lines":[{"id":1,"text":"Demo","spoken":"Demo","facts":[]}]}]},
                    {"beats":[{"scene":"title","line":1,"text":"Demo"}]})
        assert (p/"facts.json").is_file()
        assert json.loads((p/"photos.json").read_text(encoding="utf-8")) == {
            "grade":"auto","photos":[]}
        assert [call.args[0] for call in run.call_args_list] == ["doctor","new"]

def test_invalid_name(tmp_path):
    with pytest.raises(ValueError):
        d.prepare(tmp_path,"../escape",[],{}, {})


def test_preparation_rejects_invalid_upstream_voice_line_id(tmp_path):
    def create(*args,**kwargs):
        if args[0]=="new":
            args[1].mkdir()
    script={"title":"Invalid","takes":[{"take":"T01",
            "lines":[{"id":"scene_one","text":"Text","spoken":"Text"}]}]}
    with patch.object(d,"command",side_effect=create):
        with pytest.raises(ValueError,match="positive integers"):
            d.prepare(tmp_path,"invalid",{"facts":[]},script,
                      {"beats":[{"scene":"title","line":"scene_one","text":"Text"}]})


def test_preparation_rejects_invalid_beat_line(tmp_path):
    def create(*args,**kwargs):
        if args[0]=="new":
            args[1].mkdir()
    script={"title":"Valid","takes":[{"take":"T01",
            "lines":[{"id":1,"text":"Text","spoken":"Text"}]}]}
    with patch.object(d,"command",side_effect=create):
        with pytest.raises(ValueError,match="unknown narration"):
            d.prepare(tmp_path,"invalid_beat",{"facts":[]},script,
                      {"beats":[{"scene":"title","line":999,"text":"Text"}]})
