import json
import pytest
from src.code_video_planner import generate_scenes

def test_repair():
    responses=iter(["not JSON",json.dumps([dict(kind="wave",title="Wave",labels=["cycles"],values=[2],seconds=4)])])
    calls=[]
    def complete(prompt):
        calls.append(prompt)
        return next(responses)
    result=generate_scenes("A wave oscillates.",5,complete)
    assert result[0]["seconds"]==5
    assert len(calls)==2
    assert "schema or timing rejected" in calls[1]

def test_reject_executable_payload():
    calls=[]
    def complete(prompt):
        calls.append(prompt)
        return '[{"kind":"python","command":"print(1)"}]'
    with pytest.raises(ValueError,match="retry budget"):
        generate_scenes("Science",5,complete)
    assert len(calls)==3

def test_provider_failure_propagates():
    def complete(prompt):
        raise RuntimeError("provider unavailable")
    with pytest.raises(RuntimeError):
        generate_scenes("Science",5,complete)
