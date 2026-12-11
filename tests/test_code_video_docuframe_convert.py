import pytest
from src.production_v2.models import Source,Claim,ResearchDossier,Scene,VisualSpec,Script
from src.code_video_docuframe_convert import convert

def inputs():
    d=ResearchDossier("Topic","documentary","Question",sources=[Source("s","Paper","Publisher","https://example.org/paper","2020","primary")],claims=[Claim("c","A claim","established",["s"],"Evidence")],demo_mode=False)
    s=Script("documentary","Title","Question","Hook",[Scene("line1","A claim",VisualSpec("Graphic",claim_ids=["c"]))],"End")
    return d,s

def test_preserves_source():
    d,s=inputs()
    result=convert(d,s,lang="hi",vertical=True)
    assert result["facts.json"]["facts"][0]["sources"][0]["url"]==d.sources[0].url
    assert result["script.json"]["takes"][0]["lines"][0]["facts"]==["c"]
    assert result["film.json"]["format"]=="9:16"

@pytest.mark.parametrize("problem",["demo","missing","unverified","unlinked"])
def test_rejects(problem):
    d,s=inputs()
    if problem=="demo": d.demo_mode=True
    if problem=="missing": d.sources=[]
    if problem=="unverified": d.claims[0].status="needs_verification"
    if problem=="unlinked": s.scenes[0].visual.claim_ids=[]
    with pytest.raises(ValueError): convert(d,s)
