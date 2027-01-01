import json

import pytest

from core.sound_effects import cues_for
from core.tracked_edit import prepare, track


def test_relative_cues():
    assert cues_for(["deep hush", {"offset": 1.3, "sound": "fast tracker"}, "hit"], 2, 3) == [
        (2, "deep_hush"), (3.3, "fast_tracker"), (2, "impact")]
    with pytest.raises(ValueError):
        cues_for({"offset": 3, "sound": "hit"}, 2, 3)


def test_documentary_keeps_mid_shot_sounds():
    from core.pipeline import _plan_longform_edit
    shot = {"_media": {"path": "a.mp4", "type": "video"}, "_dur": 4, "_start": 0,
            "sfx": [{"sound": "hush", "offset": 2}]}
    text = "Listen for the sound"
    _plan_longform_edit({"sections": [{"narration": text}]}, [shot], [(0, 4, text)], 4)
    assert shot["sfx"] == [{"at": 2., "sound": "hush"}]


def test_board_uses_only_known_transitions(tmp_path):
    rows = [{}, {"transition": "whip pan"}, {"transition": "fade;movie=unknown"}]
    assert prepare(["a", "b", "c"], [1, 2, 3], rows, ["fade", "wipeleft"], tmp_path,
                   1920, 1080) == (["smoothleft", "wipeleft"], "")
    assert json.loads((tmp_path/"edit_storyboard.json").read_text())[2]["start"] == 3


def test_motion_and_loss(tmp_path):
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    path = tmp_path/"motion.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (200, 100))
    assert writer.isOpened()
    for i in range(11):
        frame = np.zeros((100, 200, 3), np.uint8)
        if i < 10:
            cv2.circle(frame, (30+10*i, 50), 8, (255, 255, 255), -1)
        writer.write(frame)
    writer.release()
    box = [.09, .38, .12, .24]
    points = track(path, box, 1)
    assert points[-1][1] == pytest.approx(.6, abs=.006)
    with pytest.raises(ValueError, match="lost"):
        track(path, box, 1.1)


def test_split_beat_places_one_cue_on_second_source():
    from core.pipeline import _plan_longform_edit, split_long_beat

    shot = {"_media": {"path": "a.mp4", "type": "video"}, "_dur": 8, "_start": 0,
            "tracking": {"box": [.2, .3, .1, .2]}, "sfx": {"sound": "hit", "offset": 5}}
    parts = split_long_beat(shot, lambda _: {"type": "video", "path": "b.mp4"}, 4)
    text = "Listen for the sound"
    _plan_longform_edit({"sections": [{"narration": text}]}, parts, [(0, 8, text)], 8)
    assert parts[0]["sfx"] == []
    assert "tracking" not in parts[1]
    assert parts[1]["sfx"] == [{"at": 5., "sound": "impact"}]
