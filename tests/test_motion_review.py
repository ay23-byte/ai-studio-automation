import pytest

from core.documentary_audio_engine import validate_narration_contract
from core.kokoro_local import MODEL_SHA256, VOICES_SHA256
from core.lunar_motion import disk
from core.tracked_edit import track


def test_private_narrator_requires_bound_identity():
    identity = dict(version="0.7.0", voice="am_michael", model=MODEL_SHA256,
                    bank=VOICES_SHA256, scope="private_review")
    record = dict(kokoro_identity=identity, voice="am_michael", configured_voice="am_michael",
                  voice_gender_requested="male", language="english", requested_engine="kokoro",
                  actual_engine="kokoro", signal_screen={"phrase_count": 1}, chunk_count=1,
                  voice_licensing={"blocking": True}, assembled_duration_seconds=1,
                  speech_seconds=1, words=2)
    rows = [(0, 1, "Test phrase")]
    assert validate_narration_contract(record, rows)["status"] == "REVIEW"
    for field in identity:
        bad = dict(record, kokoro_identity={**identity, field: "changed"})
        assert validate_narration_contract(bad, rows)["status"] == "FAIL"
    assert validate_narration_contract(dict(record, voice_changed=True), rows)["status"] == "FAIL"


def test_lunar_light_follows_phase():
    import numpy as np
    levels = []
    for phase in (0, .25, .5, .75, 1):
        im, mask = disk(96, phase)
        levels.append(np.asarray(im)[np.asarray(mask) > 0].mean())
    assert levels[0] < levels[1] < levels[2] > levels[3] > levels[4]
    assert levels[0] == pytest.approx(levels[4], abs=.1)


def test_similarity_tracks_rotating_zoom_and_rejects_loss(tmp_path):
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    movie = tmp_path/"zoom.avi"
    writer = cv2.VideoWriter(str(movie), cv2.VideoWriter_fourcc(*"MJPG"), 20, (320, 240))
    assert writer.isOpened()
    base = np.zeros((240, 320, 3), np.uint8)
    rng = np.random.default_rng(1)
    for x, y in rng.integers(76, 165, (80, 2)):
        cv2.circle(base, (x, y), 3, (250, 250, 250), -1)
    for i in range(21):
        affine = cv2.getRotationMatrix2D((120, 120), i, 1+.012*i)
        affine[0, 2] += 2*i
        writer.write(cv2.warpAffine(base, affine, (320, 240)))
    writer.write(np.zeros_like(base))
    writer.release()
    roi = [60/320, .25, 120/320, .5]
    last = track(movie, roi, 1.05, mode="similarity")[-1]
    assert last[1:3] == pytest.approx([.5, .5], abs=.01)
    assert last[4] == pytest.approx(1.24, abs=.04)
    assert last[5] == pytest.approx(-20, abs=1)
    with pytest.raises(ValueError, match="lost"):
        track(movie, roi, 1.1, mode="similarity")


def test_sidecar_text_only_contains_rendered_lines():
    from core.graphic_scenes import _evidence
    text = "Moon phases " * 200
    im = _evidence(text, 1., "Header", size=(640, 360))
    visible = im.info["rendered_copy"]
    assert text.startswith(visible) and 0 < len(visible) < len(text)


def test_diagram_fields_survive_planning():
    from core.pipeline import _visual_beats_for_section
    beat = dict(visual_type="diagram", diagram_type="lunar_phase", phase_range=[0, .5],
                visual_prompt="Moon phase observed from Earth", narration_anchor="The Moon",
                keywords=["Moon"], on_screen_text="Lunar phase")
    planned = _visual_beats_for_section(dict(visuals=[beat], narration="The Moon reflects light."), "science")
    assert planned[0]["phase_range"] == [0, .5]
    assert planned[0]["diagram_type"] == "lunar_phase"


def test_recovery_keeps_evidence(tmp_path):
    from core.recovery import archive_recovered_failure
    path = tmp_path / "failure_report.json"
    original = '{"job_id": 4, "status": "FAILED"}'
    path.write_text(original)
    archive_recovered_failure(tmp_path, 5)
    assert path.exists()
    archive_recovered_failure(tmp_path, 4)
    assert not path.exists()
    assert next((tmp_path/"previous_failures").glob("*.json")).read_text() == original


def test_animated_label_keys_are_not_tracking_evidence(tmp_path):
    import json
    from core.tracked_edit import prepare, keyframe_path
    keys = [[.2, .3, .2], [.8, .7, .8]]
    target = dict(mode="keyframes", keys=keys, label="Orbit")
    prepare(["clip"], [1], [{"tracking": target}], [], tmp_path, 1920, 1080)
    path = json.loads((tmp_path/"edit_storyboard.json").read_text())[0]["tracking"]["points"]
    assert path[0] == [0, .3, .2, None]
    assert path[15][1:3] == pytest.approx([.5, .5])
    assert len(path) == 30 and path[-1][-1] is None
    with pytest.raises(ValueError):
        keyframe_path(keys[::-1], 1)


def test_transcribe_final_mix_no_prompts(tmp_path, monkeypatch):
    import sys
    import types
    import json
    import numpy as np
    import core.local_evidence as le

    (tmp_path / "voice_timings.json").write_text(json.dumps([[0, .5, "Clap"], [.5, 1, "गूँज"]]))
    (tmp_path / "model.bin").write_bytes(b"test")
    monkeypatch.setenv("STUDIO_ASR_LANGUAGE", "hinglish")
    monkeypatch.setenv("STUDIO_ASR_MODEL", str(tmp_path))
    monkeypatch.setattr(le.subprocess, "check_output", lambda *a, **kw: np.zeros(16000, "<f4").tobytes())
    calls = []

    class Decoder:
        def __init__(self, path, **kwargs):
            assert kwargs["local_files_only"]

        def transcribe(self, pcm, **kwargs):
            calls.append(kwargs.get("language"))
            assert "initial_prompt" not in kwargs
            word = types.SimpleNamespace(start=0, end=.4, word="Clap")
            text = "गूँज" if calls[-1] == "hi" else "Clap"
            return [types.SimpleNamespace(text=text, words=[word])], None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Decoder))
    def score(a, b):
        return float(a != b)
    monkeypatch.setitem(sys.modules, "jiwer", types.SimpleNamespace(wer=score, cer=score))
    result = le.transcribe_mix("final.mp4", tmp_path)
    assert calls == [None, "en", "hi"]
    assert result["wer"] == 1 and result["language_routed"]["wer"] == 0


def test_doc_clip_reuse_requires_identical_sidecar_and_phase(tmp_path, monkeypatch):
    from core.jobs import Checkpoint
    from core.pipeline import _documentary_graphic

    def render(shot, duration, folder, scene, style):
        dest = folder / (scene + ".mp4")
        dest.write_bytes(b"video")
        dest.with_suffix(".mp4.source.json").write_text('{"title":"Moon"}')
        return dest

    monkeypatch.setenv("STUDIO_MOTION_ENGINE", "native")
    monkeypatch.setenv("AI_STUDIO_RESUME", "1")
    monkeypatch.setattr("core.graphic_scenes.render_graphic_scene", render)
    cp = Checkpoint(123, tmp_path, mirror_to_db=False)
    shot = dict(visual_type="diagram", diagram_type="lunar_phase", phase_range=[0, .25])

    def build():
        return _documentary_graphic(cp, shot, 8., tmp_path, "graphic_0_1", {})

    first = build()
    assert build() == first
    first.with_suffix(".mp4.source.json").write_text("{}")
    second = build()
    assert second != first
    shot["phase_range"] = [.25, .5]
    third = build()
    assert third != second
    third.write_bytes(b"changed")
    assert build() != third


def test_sunlight_moves_toward_orbit_at_new_moon():
    import numpy as np
    from core.lunar_motion import frame

    def rays(t):
        image = np.asarray(frame((960, 540), "New moon", [0, .07], t))
        band = image[181:350, 362:510].astype(float)
        return np.where((band[:, :, 0] - band[:, :, 2]) > 40)

    # A quarter of one ray spacing advances left while the disk is mostly dark.
    _, before = rays(0)
    _, after = rays(1 / 24)
    assert len(before) > 100 and len(after) > 100
    assert 8 < before.min() - after.min() < 16


def test_documentary_aac_headroom(monkeypatch):
    from core.editor_longform import _audio_master_filter

    monkeypatch.delenv("DOCUMENTARY_TRUE_PEAK_DBFS", raising=False)
    assert "TP=-1.6:" in _audio_master_filter()
