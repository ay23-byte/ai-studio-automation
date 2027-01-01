from core.news_motion import portrait
from core.news_auto import template_script


def test_bulletin_keeps_source_text_and_varies_layout():
    story = dict(headline="The new bridge opened on Monday", sources=[
        dict(title="The new bridge opened on Monday", publisher="City News",
             published="2026-01-05", text_snippet="The bridge links two districts."),
        dict(title="Two districts connected by a new bridge", publisher="Evening News",
             published="2026-01-06")])
    scenes = template_script(story)["scenes"]
    assert scenes[3]["visual_type"] == "timeline"
    assert scenes[1]["sfx"] == "paper"
    assert "City News" in scenes[4]["image"] and "Evening News" in scenes[4]["image"]
    for i, layout in [(0, "lead"), (1, "detail"), (2, "report"), (4, "credits")]:
        scene = scenes[i]
        assert scene["bulletin_layout"] == layout
        complete = portrait(scene, 1)
        assert complete.info["rendered_copy"] == scene["on_screen_text"]
        assert complete.size == (1080, 1920)
        assert complete.tobytes() != portrait(scene, .1).tobytes()


def test_oversize_news_copy_falls_back():
    assert portrait({"bulletin_layout": "lead", "on_screen_text": "a"*250}, 1) is None


def test_comparison_preserves_visible_numbers_and_separate_caption_rail(tmp_path):
    from core.pipeline import _make_ass_shorts

    path = tmp_path/"clip.ass"
    _make_ass_shorts([(0, 2, "a sentence"), (2, 4, "second sentence")],
                     "", "", 4, [], path, False, comparison_scenes={1})
    lines = [line for line in path.read_text().splitlines() if ",Cap," in line]
    assert len(lines) == 2
    assert "pos(" not in lines[0]
    assert r"\pos(540,1480)" in lines[1]


def test_cached_browser_selection_respects_config(tmp_path, monkeypatch):
    from core.browser_motion import browser_environment, template_digest
    from pathlib import Path
    import os

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("HYPERFRAMES_BROWSER_PATH", raising=False)
    before = template_digest()
    folder = tmp_path / ".cache/hyperframes/chrome/chrome-headless-shell/version/bin"
    folder.mkdir(parents=True)
    path = folder/("chrome-headless-shell.exe" if os.name == "nt" else "chrome-headless-shell")
    path.write_bytes(b"test")
    path.chmod(0o755)
    assert browser_environment()["HYPERFRAMES_BROWSER_PATH"] == str(path)
    assert template_digest() != before
    monkeypatch.setenv("HYPERFRAMES_BROWSER_PATH", "configured")
    assert browser_environment()["HYPERFRAMES_BROWSER_PATH"] == "configured"
