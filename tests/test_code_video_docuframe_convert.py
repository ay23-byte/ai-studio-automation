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
    assert result["facts.json"]["topic"]==d.topic
    assert result["script.json"]["takes"][0]["take"]=="T01_main"
    assert type(result["script.json"]["takes"][0]["lines"][0]["id"]) is int
    assert result["film.json"]["beats"][0]["line"]==1

@pytest.mark.parametrize("problem",["demo","missing","unverified","unlinked"])
def test_rejects(problem):
    d,s=inputs()
    if problem=="demo": d.demo_mode=True
    if problem=="missing": d.sources=[]
    if problem=="unverified": d.claims[0].status="needs_verification"
    if problem=="unlinked": s.scenes[0].visual.claim_ids=[]
    with pytest.raises(ValueError): convert(d,s)


def test_multiple_scenes_map_to_distinct_numeric_upstream_segments():
    d,s=inputs()
    s.scenes.append(Scene("another_source_scene","Second source-linked narration",
                          VisualSpec("Graphic",claim_ids=["c"])))
    result=convert(d,s)
    script=result["script.json"]
    beats=result["film.json"]["beats"]
    assert [line["id"] for line in script["takes"][0]["lines"]]==[1,2]
    assert [beat["line"] for beat in beats]==[1,2]
    assert all(type(line["id"]) is int for line in script["takes"][0]["lines"])
    assert all("take" in take and "id" not in take for take in script["takes"])
    # Numeric source segments are stable even if the upstream V2 scene IDs
    # are descriptive strings; research IDs must remain untouched.
    assert all(line["facts"]==["c"] for line in script["takes"][0]["lines"])


def test_no_authorship_or_checked_date_is_invented():
    d,s=inputs()
    produced=convert(d,s)
    assert "checked" not in produced["facts.json"]
    assert produced["facts.json"]["facts"][0]["sources"][0]["url"]=="https://example.org/paper"


def test_short_evidence_beats_do_not_fabricate_youtube_chapters():
    dossier,script=inputs()
    output=convert(dossier,script)
    beats=output["film.json"]["beats"]
    assert beats and all(beat["chapter"] is False for beat in beats)
    assert all(beat["source"] for beat in beats)
