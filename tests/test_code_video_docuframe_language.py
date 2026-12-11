import pytest
from src.code_video_docuframe_language import localize,script_digest

def fixture():
    data={"facts.json":{"facts":[{"id":"C1","claim":"Waves transfer energy"}]},"script.json":{"lang":"en","takes":[{"lines":[{"id":"L1","text":"Waves transfer energy","spoken":"Waves transfer energy","facts":["C1"]}]}]},"film.json":{"beats":[]}}
    review={"approved":True,"reviewer":"editor","language":"hi","script_sha256":script_digest(data),"lines":{"L1":{"text":"तरंगें ऊर्जा का संचार करती हैं।","spoken":"तरंगें ऊर्जा का संचार करती हैं।"}}}
    return data,review

def test_localization():
    data,review=fixture()
    result=localize(data,review,"hi")
    assert result["facts.json"]==data["facts.json"]
    assert result["film.json"]==data["film.json"]
    assert result["script.json"]["lang"]=="hi"
    assert result["script.json"]["takes"][0]["lines"][0]["facts"]==["C1"]
    assert data["script.json"]["lang"]=="en"

@pytest.mark.parametrize("key",["approved","script_sha256","lines","language"])
def test_invalid_review(key):
    data,review=fixture()
    review[key]={} if key=="lines" else False
    with pytest.raises(ValueError):
        localize(data,review,"hi")
