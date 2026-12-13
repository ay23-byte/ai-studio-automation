import pytest
from src.code_video_docuframe_dossier import convert,digest

def fixture():
    packet={"topic":"Waves","status":"REVIEW_REQUIRED","sources":[{"title":"Waves","publisher":f"Publisher {i}","url":f"https://example.org/{i}","passages":["Waves transfer energy."],"retrieved_at":"2026-12-01","license":""} for i in range(3)]}
    review={"packet_sha256":digest(packet),"approved":True,"reviewer":"editor","thesis":"Wave physics","claims":[{"source_index":i,"quote":"Waves transfer energy.","claim":["Waves transfer energy.","Waves can carry energy.","Energy is transferred by waves."][i],"published_at":"2020-01-01","reliability":"reputable"} for i in range(3)]}
    return packet,review

def test_reviewed_dossier():
    p,r=fixture()
    d=convert(p,r)
    assert not d.demo_mode
    assert len(d.sources)==3
    assert all(c.evidence=="Waves transfer energy." for c in d.claims)

@pytest.mark.parametrize("change",["quote","approved","packet_sha256","source_index"])
def test_reject_invalid_review(change):
    p,r=fixture()
    if change in ("quote","source_index"):
        r["claims"][0][change]="fabricated" if change=="quote" else -1
    else:
        r[change]=False
    with pytest.raises(ValueError):
        convert(p,r)

@pytest.mark.parametrize("mutation",["reviewer","claim_number","duplicate_claim","empty_thesis"])
def test_refuse_unverifiable_or_ambiguous_editorial_evidence(mutation):
    packet,review=fixture()
    if mutation=="reviewer":
        review["reviewer"]=None
    elif mutation=="claim_number":
        review["claims"][0]["claim"]="In 2024, waves transferred energy."
    elif mutation=="duplicate_claim":
        review["claims"][1]["claim"]=review["claims"][0]["claim"]
    else:
        review["thesis"]=""
    with pytest.raises(ValueError):
        convert(packet,review)


def test_exact_numeric_support_is_preserved():
    packet,review=fixture()
    packet["sources"][0]["passages"]=["A survey counted 24 reported waves during the interval."]
    review["packet_sha256"]=digest(packet)
    review["claims"][0]["quote"]="A survey counted 24 reported waves during the interval."
    review["claims"][0]["claim"]="The survey counted 24 waves."
    result=convert(packet,review)
    assert result.claims[0].text.endswith("24 waves.")


@pytest.mark.parametrize("text,expected",[
    ("In 2024, waves transferred energy.", {"2024"}),
    ("Growth was 12.5% and count was 1,200.", {"12.5%", "1,200"}),
    ("Waves transfer energy.", set()),
])
def test_numeric_token_extraction(text,expected):
    from src.code_video_docuframe_dossier import _numbers
    assert _numbers(text)==expected
