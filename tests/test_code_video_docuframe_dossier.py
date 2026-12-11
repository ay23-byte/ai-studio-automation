import pytest
from src.code_video_docuframe_dossier import convert,digest

def fixture():
    packet={"topic":"Waves","status":"REVIEW_REQUIRED","sources":[{"title":"Waves","publisher":f"Publisher {i}","url":f"https://example.org/{i}","passages":["Waves transfer energy."]} for i in range(3)]}
    review={"packet_sha256":digest(packet),"approved":True,"reviewer":"editor","thesis":"Wave physics","claims":[{"source_index":i,"quote":"Waves transfer energy.","claim":"Waves transfer energy.","published_at":"2020-01-01","reliability":"reputable"} for i in range(3)]}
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
