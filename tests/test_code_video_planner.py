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


def test_scientific_parameter_prompt_matches_router_schema():
    from src.code_video_router import select
    from core.code_video_v3 import validate
    prompts=[]
    scene={"kind":"wave","title":"Wave phase example",
           "labels":["amplitude","frequency","phase"],
           "values":[1.0,2.0,5.78],"seconds":3}
    def complete(prompt):
        prompts.append(prompt)
        return json.dumps([scene])
    planned=generate_scenes("A shifted sine wave.",3,complete)
    validate(planned[0])
    name,parameters=select(planned[0])
    assert name=="manim"
    assert parameters["phase"]==5.78
    assert "phase in the range 0..6.28" in prompts[0]
    assert "-6.3..6.3" not in prompts[0]


def test_negative_phase_is_rejected_by_strict_scene_schema():
    from core.code_video_v3 import validate
    scene={"kind":"wave","title":"Invalid negative phase",
           "labels":["amplitude","frequency","phase"],
           "values":[1.0,2.0,-0.5],"seconds":3}
    with pytest.raises(ValueError,match="Invalid value"):
        validate(scene)
