import pytest
from src.code_video_sequence import _assembly_timeout


@pytest.mark.parametrize("duration,budget", [(2,600),(300,1320),(1800,7320)])
def test_assembly_budget(duration,budget):
    assert _assembly_timeout(duration)==budget


@pytest.mark.parametrize("duration", [0,1801,float("inf"),float("nan")])
def test_invalid_duration(duration):
    with pytest.raises(ValueError):
        _assembly_timeout(duration)
