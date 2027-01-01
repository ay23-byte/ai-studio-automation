from unittest.mock import patch
import pytest
from src import code_video_runner as runner

def test_runner_wires_provider_and_assembly():
    with patch.object(runner,"probe_streams",return_value={"has_audio":True,"duration_seconds":5}), \
         patch.object(runner,"complete_with_fallbacks",return_value='[{"kind":"wave","title":"Wave","labels":["cycles"],"values":[2],"seconds":5}]') as llm, \
         patch.object(runner,"assemble",return_value="out.mp4") as assemble:
        assert runner.build("Wave","voice.wav","out.mp4","cache",vertical=True)=="out.mp4"
        assert llm.call_args.kwargs["json_mode"] is False
        assert assemble.call_args.args[0][0]["seconds"]==5
        assert assemble.call_args.kwargs["vertical"] is True

def test_no_audio_rejects_before_provider():
    with patch.object(runner,"probe_streams",return_value={"has_audio":False}), \
         patch.object(runner,"complete_with_fallbacks") as llm:
        with pytest.raises(ValueError):
            runner.build("Wave","bad.mp4","out.mp4","cache")
        llm.assert_not_called()
