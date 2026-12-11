import pytest
from src.code_video_router import select

@pytest.mark.parametrize("kind,seconds,backend",[("wave",4,"manim"),("orbit",4,"blender"),("bars",4,"svg"),("timeline",4,"svg"),("wave",1,"native")])
def test_route(kind,seconds,backend):
    scene={"kind":kind,"title":"Concept","labels":["A"],"values":[1],"seconds":seconds}
    assert select(scene)[0]==backend

def test_invalid_scene():
    with pytest.raises(ValueError):
        select({"kind":"arbitrary code"})
