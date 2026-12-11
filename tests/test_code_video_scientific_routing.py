from unittest.mock import patch
from src import code_video_runner as runner

def test_scientific_option_reaches_assembler():
    scenes=[dict(kind="wave",title="Sine wave",labels=["cycles"],values=[2],seconds=5)]
    with patch.object(runner,"probe_streams",return_value={"has_audio":True,"duration_seconds":5}), patch.object(runner,"generate_scenes",return_value=scenes), patch.object(runner,"assemble",return_value="out.mp4") as assemble:
        assert runner.build("Sine wave","voice.wav","out.mp4","cache",scientific=True,complete=lambda _: "")=="out.mp4"
        assemble.assert_called_once_with(scenes,"voice.wav","out.mp4","cache",vertical=False,scientific=True)
