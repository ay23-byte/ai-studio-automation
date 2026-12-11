import math
import pytest
from src.code_video_blender import validate_parameters,position

def spec():
    return dict(radius=3,cycles=1,inclination=30,seconds=4)

def test_orbit_radius():
    s=validate_parameters(spec())
    for t in (0,.25,.5,.75,1):
        assert math.sqrt(sum(x*x for x in position(s,t)))==pytest.approx(3)

@pytest.mark.parametrize("change",[{"radius":0},{"cycles":100},{"inclination":float("nan")},{"seconds":True},{"script":"exec"}])
def test_invalid(change):
    with pytest.raises(ValueError):
        validate_parameters(dict(spec(),**change))
