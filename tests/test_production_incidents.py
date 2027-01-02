import hashlib
from unittest.mock import Mock

from core import documentary_research_engine as research
from core.documentary_edl import build_edit_decision_list
from core.pipeline import _resume_documentary_beat, split_long_beat
from core.voice import _english_spoken_forms
from src.narration_phrase_qa import score


def test_live_and_cached_evidence_require_subject_terms(tmp_path, monkeypatch):
    topic = "How the Hubble Space Telescope sees the universe"
    urls = ["https://example.org/economy", "https://example.org/observatory"]
    texts = ["India managed significant disruptions to the supply of crude oil, LPG and LNG through diversified sourcing.",
             "The Hubble Space Telescope observes distant galaxies and captures their light above the atmosphere."]
    rows = [dict(url=url, title="Economy and oil supply", publisher="Example") for url in urls]
    pages = {}
    monkeypatch.setenv("AI_STUDIO_SOURCE_CACHE_DIR", str(tmp_path))
    for url, text in zip(urls, texts):
        text = (text + " ") * 3
        page = dict(text=text, requested_url=url, final_url=url, status="retrieved", http_status=200,
                    content_sha256=hashlib.sha256(text.encode()).hexdigest())
        pages[url] = page
        research._store_source_page(url, page)
    for packet in (research.load_cached_source_rows(topic),
                   research.documentary_source_packet(rows, pages.get, topic=topic)):
        assert [row["url"] for row in packet] == urls[1:]


def test_split_and_restored_beats_consume_passage_once(tmp_path):
    text = "Look at the sky. A thin crescent appears."
    path = tmp_path / "shot.mp4"
    path.write_bytes(b"x"*1200)
    media = {"type": "video", "path": str(path)}
    shot = dict(narration_anchor="Look at", narration_passage=text, _chapter_index=0,
                _start=0., _dur=20., _media=media)
    parts = split_long_beat(shot.copy(), lambda i: media, 10)
    result = {"parts":[dict(media=media, offset=i*10., duration=10., beat_part=i+1, beat_parts=2)
                       for i in range(2)]}
    checkpoint = Mock(build_dir=tmp_path)
    checkpoint.get.return_value = {"result": result}
    checkpoint.is_done.return_value = True
    resumed = _resume_documentary_beat(checkpoint, "beat", "signature", shot, result)
    for items in (parts, resumed):
        edl = build_edit_decision_list(items, [dict(narration=text, _start=0, _dur=20)], 20)
        assert [r.get("narration_passage") for r in edl["timeline"]] == [text, None]


def test_decoder_variants_do_not_hide_substitutions(monkeypatch):
    for lang in ("hindi", "hinglish"):
        assert score("डॉनल्ड ट्रंप", "डोनाल्ड ट्रंप", language=lang)["status"] == "PASS"
        for reference, heard in [("डॉनल्ड ट्रंप", "डोनाल्ड क्रैम्प"), ("राज़", "रास"),
                                 ("व्हील डिस्क", "भील डिस्क")]:
            assert score(reference, heard, language=lang)["status"] == "REVIEW"
    assert score("invisible brake", "invisible break", language="english")["status"] == "PASS"
    assert score("brake pedal", "break pedal", language="english")["status"] == "REVIEW"
    monkeypatch.setenv("TTS_ENGLISH_SPOKEN_FORMS", "1")
    monkeypatch.setenv("TTS_ACRONYM_LETTER_SPELLING", "1")
    assert "O N O" in _english_spoken_forms("a supernova like 2023ONO")
