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


def test_roman_hinglish_is_reviewable_without_devanagari():
    data,review=fixture()
    review["language"]="hinglish"
    review["lines"]["L1"]={
        "text":"Ye waves energy transfer karti hain.",
        "spoken":"Ye waves energy transfer karti hain."}
    localized=localize(data,review,"hinglish")
    assert localized["script.json"]["lang"]=="hi"
    assert "Ye waves" in localized["script.json"]["takes"][0]["lines"][0]["spoken"]
    assert localized["facts.json"]==data["facts.json"]
    assert localized["film.json"]==data["film.json"]


def test_hindi_still_requires_devanagari():
    data,review=fixture()
    review["lines"]["L1"]={"text":"Ye wave kaise chalti hai?",
                           "spoken":"Ye wave kaise chalti hai?"}
    with pytest.raises(ValueError,match="Devanagari"):
        localize(data,review,"hi")


def _numeric_fixture():
    data={"facts.json":{"facts":[{"id":"C1","claim":"A survey counted 24 waves"}]},
          "script.json":{"lang":"en","takes":[{"lines":[
              {"id":"L1","text":"A survey counted 24 reported waves in 2024.",
               "spoken":"A survey counted 24 reported waves in 2024.",
               "facts":["C1"]}]}]},
          "film.json":{"beats":[]}}
    review={"approved":True,"reviewer":"editor","language":"hi",
            "script_sha256":script_digest(data),
            "lines":{"L1":{"text":"","spoken":""}}}
    return data,review


def test_translation_changing_a_number_is_rejected():
    data,review=_numeric_fixture()
    review["lines"]["L1"]={"text":"सर्वेक्षण ने 25 तरंगें 2024 में गिनीं।",
                           "spoken":"सर्वेक्षण ने 25 तरंगें 2024 में गिनीं।"}
    with pytest.raises(ValueError,match="numbers"):
        localize(data,review,"hi")


def test_translation_preserving_numbers_is_accepted():
    data,review=_numeric_fixture()
    review["lines"]["L1"]={"text":"सर्वेक्षण ने 2024 में 24 तरंगें गिनीं।",
                           "spoken":"सर्वेक्षण ने 2024 में 24 तरंगें गिनीं।"}
    localized=localize(data,review,"hi")
    text = localized["script.json"]["takes"][0]["lines"][0]["text"]
    assert "24" in text and "2024" in text and "25" not in text


def test_translation_dropping_a_number_is_rejected():
    data,review=_numeric_fixture()
    review["lines"]["L1"]={"text":"सर्वेक्षण ने कई तरंगें गिनीं।",
                           "spoken":"सर्वेक्षण ने कई तरंगें गिनीं।"}
    with pytest.raises(ValueError,match="numbers"):
        localize(data,review,"hi")


def test_hinglish_rejects_non_linguistic_review(tmp_path):
    data,review=fixture()
    review["language"]="hinglish"
    review["lines"]["L1"]={"text":"12345?!", "spoken":"12345?!"}
    with pytest.raises(ValueError,match="letters"):
        localize(data,review,"hinglish")


def test_reviewer_must_be_real_nonempty_text():
    data,review=fixture()
    review["reviewer"]=None
    with pytest.raises(ValueError,match="reviewer"):
        localize(data,review,"hi")


def test_review_digest_rejects_source_mutation_after_translation():
    data,review=fixture()
    data["facts.json"]["facts"][0]["claim"]="The research claim was silently changed."
    with pytest.raises(ValueError,match="exact original"):
        localize(data,review,"hi")


def test_numeric_upstream_line_ids_use_string_json_review_keys():
    data,review=fixture()
    data["script.json"]["takes"][0]["lines"][0]["id"]=1
    data["script.json"]["takes"][0]["take"]="T01_main"
    review["script_sha256"]=script_digest(data)
    review["lines"]={"1":review["lines"]["L1"]}
    localized=localize(data,review,"hi")
    assert localized["script.json"]["takes"][0]["lines"][0]["id"]==1
    assert localized["script.json"]["takes"][0]["take"]=="T01_main"
    assert localized["facts.json"]==data["facts.json"]
