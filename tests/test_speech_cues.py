import json
import pytest
from core import speech_cues as cue
from core.pipeline import _ts


def clock(text):
    return [dict(start=i*.5,end=i*.5+.4,text=w) for i,w in enumerate(text.split())]


def test_cut_respects_title_and_chapter_end():
    text = "The Moon changes shape. Now watch that bright edge move."
    section = dict(narration=text,_start=0,_dur=5.2)
    beats = [dict(narration_passage=t) for t in ('The Moon changes shape.', 'Now watch that bright edge move.')]
    words = clock(text)
    assert cue.beat_lengths(section, beats, words, .6)==pytest.approx([1.4,3.2])
    assert cue.beat_lengths(section, beats, words, 1.8) is None
    assert cue.beat_lengths(section, beats, words[:5], 0) is None
    assert cue.beat_lengths(section, beats[::-1], words, 0) is None


def test_refine_only_burned_captions_with_strong_evidence(tmp_path):
    path = tmp_path/'subs.ass'
    text = ('Dialogue: 1,0:00:00.00,0:00:02.00,Hook,,0,0,0,,Title\n'
            'Dialogue: 0,0:00:00.00,0:00:01.40,Cap,,0,0,0,,{\\b1}One two\n'
            'Dialogue: 0,0:00:01.40,0:00:02.00,Cap,,0,0,0,,Three four\n')
    path.write_text(text)
    cue.refine(path, clock("मेरा भारत महान है"), _ts)
    assert path.read_text()==text
    assert json.loads((tmp_path/"caption_refinement.json").read_text())["status"]=="REVIEW"
    cue.refine(path, clock("one, two three FOUR"), _ts)
    assert path.read_text()==text.replace("01.40","00.95")


def test_disabled_needs_no_model(monkeypatch,tmp_path):
    monkeypatch.delenv("STUDIO_ALIGN_SPEECH",raising=False)
    assert cue.measure(tmp_path,tmp_path/'absent.wav','english',2)==[]


def test_new_lunar_views_move():
    from core.lunar_motion import frame
    variants=set()
    for view in ('sequence','light','rotation','orbit'):
        first=frame((480,270),'New moon',[0,.125],.1,view)
        last=frame((480,270),'New moon',[0,.125],.9,view)
        assert first.tobytes()!=last.tobytes()
        variants.add(first.tobytes())
    assert len(variants)==4


def test_review_exposes_late_and_unmatched_words(tmp_path):
    path = tmp_path/'subs.ass'
    path.write_text('Dialogue: 0,0:00:00.00,0:00:00.40,Cap,,0,0,0,,One two six\n')
    result = cue.review(path,clock('one two three'))
    assert result['matched']==2 and result['caption_tokens']==3
    assert result['outside_over_250ms']==1
    assert result['exceptions'][0]['outside_ms']==300
    assert not result['certified']
