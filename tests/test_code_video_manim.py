import math
import pytest
from src.code_video_manim import validate_parameters,evaluate

def spec():
    return dict(function="sine",amplitude=2,frequency=1,phase=0,seconds=4)

def test_function_values():
    assert evaluate(validate_parameters(spec()),math.pi/2)==pytest.approx(2)

@pytest.mark.parametrize("change",[{"amplitude":float("nan")},{"frequency":100},{"seconds":0},{"function":"exec"},{"phase":True},{"code":"print(1)"}])
def test_reject_invalid_parameters(change):
    with pytest.raises(ValueError):
        validate_parameters(dict(spec(),**change))
