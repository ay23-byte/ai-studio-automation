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
        p=d.prepare(tmp_path,"film",[],{"title":"Example"},{"beats":[]})
        assert (p/"facts.json").is_file()
        assert json.loads((p/"photos.json").read_text(encoding="utf-8")) == {
            "grade":"auto","photos":[]}
        assert run.call_args.args[0]=="check"

def test_invalid_name(tmp_path):
    with pytest.raises(ValueError):
        d.prepare(tmp_path,"../escape",[],{}, {})
