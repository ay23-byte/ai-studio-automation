import pytest
from src.code_video_router import select


def scene(kind, seconds, labels=None, values=None):
    return {"kind":kind,"title":"Concept","labels":labels or ["A"],
            "values":values or [1],"seconds":seconds}


@pytest.mark.parametrize("kind,expected",[
    ("wave","native"),("orbit","native"),("bars","svg"),("timeline","svg"),
    ("line","svg"),("chart","svg"),("text","svg"),("diagram","svg")])
def test_generic_scenes_do_not_invent_scientific_parameters(kind,expected):
    assert select(scene(kind,4))[0]==expected


def test_manim_uses_explicit_wave_parameters():
    backend,spec=select(scene("wave",4,["amplitude","frequency","phase"],[1.5,2.4,0.7]))
    assert backend=="manim"
    assert spec["amplitude"]==1.5 and spec["frequency"]==2.4
    assert spec["phase"]==0.7 and spec["function"]=="sine"


def test_blender_uses_explicit_orbit_parameters():
    backend,spec=select(scene("orbit",4,["radius","cycles","inclination"],[3,1.8,35]))
    assert backend=="blender"
    assert spec["radius"]==3 and spec["cycles"]==1.8
    assert spec["inclination"]==35


def test_out_of_range_semantics_fail_closed():
    with pytest.raises(ValueError):
        select(scene("wave",4,["amplitude","frequency","phase"],[1,99,0]))
    with pytest.raises(ValueError):
        select(scene("orbit",4,["radius","cycles","inclination"],[3,1,90]))


def test_invalid_scene():
    with pytest.raises(ValueError):
        select({"kind":"arbitrary code"})
