import json
import os
import subprocess
import pytest
from core.ffmpeg_utils import ffmpeg_bin, tools_available, probe_streams
from src.code_video_sequence import plan, assemble

def scene(kind="wave"):
    return dict(kind=kind,title="Science",labels=["A"],values=[2],seconds=2)

def test_frame_allocation():
    result=plan([scene(),scene(),scene()], 7.13)
    assert sum(round(s["seconds"]*24) for s in result)==round(7.13*24)

def test_reject_impossible_timing():
    with pytest.raises(ValueError):
        plan([scene(),scene()],1)

@pytest.mark.parametrize("vertical",[False,True])
def test_real_narrated_sequence(tmp_path,vertical):
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    audio=tmp_path/"narration.wav"
    subprocess.run([ffmpeg_bin(),"-v","error","-f","lavfi","-i","sine=frequency=440:duration=2",str(audio)],check=True,timeout=30)
    cache=tmp_path/"cache"
    output=tmp_path/"final.mp4"
    assemble([scene(),scene("bars")],audio,output,cache,vertical=vertical)
    info=probe_streams(output)
    assert info["has_audio"] and info["has_video"]
    assert abs(info["duration_seconds"]-2)<.12
    assert (info["width"],info["height"])==((1080,1920) if vertical else (1920,1080))
    before={p.name:p.stat().st_mtime_ns for p in cache.glob("*.mp4")}
    assert len(before)==2
    assemble([scene(),scene("bars")],audio,output,cache,vertical=vertical)
    assert before=={p.name:p.stat().st_mtime_ns for p in cache.glob("*.mp4")}
    from src.code_video_sequence import _cache_trusted
    clips=sorted(cache.glob("*.mp4"))
    assert all(_cache_trusted(clip, 1, vertical) for clip in clips)
    # Appending bytes often leaves ffprobe metadata unchanged, so the receipt
    # must reject a damaged clip independent of stream probing.
    corrupt=clips[0]
    with corrupt.open("ab") as cache_writer:
        cache_writer.write(b"unexpected trailing payload")
    assert not _cache_trusted(corrupt, 1, vertical)
    after_damage=corrupt.stat().st_mtime_ns
    assemble([scene(),scene("bars")],audio,output,cache,vertical=vertical)
    assert corrupt.stat().st_mtime_ns!=after_damage
    assert all(_cache_trusted(clip, 1, vertical) for clip in clips)
    assert probe_streams(output)["has_audio"]
    from core.review_contract import decode_check
    assert decode_check(output, duration_seconds=2)["decoded"] is True
    if vertical:
        # The old accepted MP4 must survive if a candidate fails full decode.
        from unittest.mock import patch
        original=output.read_bytes()
        with patch("core.review_contract.decode_check", return_value={"decoded": False}):
            with pytest.raises(RuntimeError,match="full audio/video decode"):
                assemble([scene(),scene("bars")],audio,output,cache,vertical=vertical)
        assert output.read_bytes()==original


def test_corrupt_cache_receipt_is_rejected(tmp_path, monkeypatch):
    from src import code_video_sequence as sequence
    clip=tmp_path/"scene.mp4"
    clip.write_bytes(b"synthetic bytes")
    monkeypatch.setattr(sequence, "_valid_clip", lambda *_args, **_kwargs: True)
    sequence._seal_cache(clip)
    assert sequence._cache_trusted(clip, 2, False)
    receipt=sequence._cache_receipt(clip)
    receipt.write_text('{"schema":1,"sha256":"bad","bytes":15}',encoding="utf-8")
    assert not sequence._cache_trusted(clip, 2, False)
    receipt.write_text("{malformed",encoding="utf-8")
    assert not sequence._cache_trusted(clip, 2, False)
    receipt.unlink()
    assert not sequence._cache_trusted(clip, 2, False)

def test_preflight_disk_space_rejects_low_disk(tmp_path, monkeypatch):
    import shutil
    from src import code_video_sequence as seq
    class Usage:
        free = 100 * 1024 * 1024  # 100 MB
    monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage())
    with pytest.raises(RuntimeError, match="Insufficient disk space"):
        seq._preflight_disk_space(tmp_path, min_free_gb=2)


def test_preflight_disk_space_passes_when_enough(tmp_path, monkeypatch):
    import shutil
    from src import code_video_sequence as seq
    class Usage:
        free = 10 * 1024 ** 3  # 10 GB
    monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage())
    free = seq._preflight_disk_space(tmp_path, min_free_gb=2)
    assert free == 10.0

def test_missing_cached_clip_is_regenerated_and_others_reused(tmp_path):
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    audio=tmp_path/"narration.wav"
    subprocess.run([ffmpeg_bin(),"-v","error","-f","lavfi","-i","sine=frequency=440:duration=2",str(audio)],check=True,timeout=30)
    cache=tmp_path/"cache"
    output=tmp_path/"final.mp4"
    assemble([scene(),scene("bars")],audio,output,cache)
    clips=sorted(cache.glob("*.mp4"))
    assert len(clips)==2
    victim=clips[0]
    survivor=clips[1]
    survivor_mtime=survivor.stat().st_mtime_ns
    victim.unlink()
    receipt=victim.with_name(victim.name + ".receipt.json")
    if receipt.exists():
        receipt.unlink()
    assemble([scene(),scene("bars")],audio,output,cache)
    assert victim.exists()
    assert survivor.stat().st_mtime_ns == survivor_mtime
    from core.review_contract import decode_check
    assert decode_check(output, duration_seconds=2)["decoded"] is True

def test_three_consecutive_runs_succeed(tmp_path):
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    audio=tmp_path/"narration.wav"
    subprocess.run([ffmpeg_bin(),"-v","error","-f","lavfi","-i","sine=frequency=440:duration=2",str(audio)],check=True,timeout=30)
    cache=tmp_path/"cache"
    for i in range(3):
        output=tmp_path/f"final-{i}.mp4"
        assemble([scene(),scene("bars")],audio,output,cache)
        info=probe_streams(output)
        assert info["has_audio"] and info["has_video"]
        assert abs(info["duration_seconds"]-2)<.12
        from core.review_contract import decode_check
        assert decode_check(output, duration_seconds=2)["decoded"] is True


def test_concurrent_assembly_shared_cache_produces_valid_outputs(tmp_path):
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    import concurrent.futures
    audio=tmp_path/"narration.wav"
    subprocess.run([ffmpeg_bin(),"-v","error","-f","lavfi","-i","sine=frequency=440:duration=2",str(audio)],check=True,timeout=30)
    cache=tmp_path/"cache"
    scenes=[scene(),scene("bars")]
    def run(i):
        out=tmp_path/f"final-{i}.mp4"
        assemble(scenes,audio,out,cache)
        return out
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        outputs=list(pool.map(run, range(2)))
    for output in outputs:
        info=probe_streams(output)
        assert info["has_audio"] and info["has_video"]
        assert abs(info["duration_seconds"]-2)<.12
        from core.review_contract import decode_check
        assert decode_check(output, duration_seconds=2)["decoded"] is True
    # shared cache should contain valid receipts for both scene clips
    clips=sorted(cache.glob("*.mp4"))
    assert len(clips)==2
    from src.code_video_sequence import _cache_trusted
    assert all(_cache_trusted(p, 1, False) for p in clips)

def test_changed_scene_config_does_not_reuse_stale_cache(tmp_path):
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    audio=tmp_path/"narration.wav"
    subprocess.run([ffmpeg_bin(),"-v","error","-f","lavfi","-i","sine=frequency=440:duration=2",str(audio)],check=True,timeout=30)
    cache=tmp_path/"cache"
    out1=tmp_path/"final-1.mp4"
    out2=tmp_path/"final-2.mp4"
    assemble([scene(),scene("bars")],audio,out1,cache)
    before=sorted(cache.glob("*.mp4"))
    assert len(before)==2
    # changed scene config must produce new clips, not reuse stale ones
    changed=[dict(scene(), values=[9]), dict(scene("bars"), values=[7])]
    assemble(changed,audio,out2,cache)
    after=sorted(cache.glob("*.mp4"))
    assert len(after) == 4
    from core.review_contract import decode_check
    assert decode_check(out2, duration_seconds=2)["decoded"] is True

def test_assemble_rejects_low_disk_before_render(tmp_path, monkeypatch):
    import shutil
    from src import code_video_sequence as seq
    class Usage:
        free = 100 * 1024 * 1024  # 100 MB
    monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage())
    # fake a valid audio probe so we get past narration validation
    monkeypatch.setattr(seq, "probe_streams", lambda p: {"has_audio": True, "duration_seconds": 2.0})
    with pytest.raises(RuntimeError, match="Insufficient disk space"):
        seq.assemble([scene()], tmp_path/"n.wav", tmp_path/"out.mp4", tmp_path/"cache")

def test_prune_scene_cache_removes_stale_temp_and_keeps_active(tmp_path):
    from src.code_video_sequence import prune_scene_cache
    cache = tmp_path / "cache"
    cache.mkdir()
    old_tmp = cache / ".cache-receipt-abc.json"
    old_tmp.write_text("{}", encoding="utf-8")
    os.utime(old_tmp, (1, 1))  # very old
    fresh_tmp = cache / ".cache-receipt-fresh.json"
    fresh_tmp.write_text("{}", encoding="utf-8")
    keep_mp4 = cache / "keep.mp4"
    keep_mp4.write_bytes(b"video")
    keep_receipt = cache / "keep.mp4.receipt.json"
    keep_receipt.write_text("{}", encoding="utf-8")
    # make them old - but they are kept
    os.utime(keep_mp4, (1, 1))
    os.utime(keep_receipt, (1, 1))
    old_mp4 = cache / "old.mp4"
    old_mp4.write_bytes(b"old")
    old_receipt = cache / "old.mp4.receipt.json"
    old_receipt.write_text("{}", encoding="utf-8")
    os.utime(old_mp4, (1, 1))
    os.utime(old_receipt, (1, 1))
    unrelated = cache / "notes.txt"
    unrelated.write_text("keep me", encoding="utf-8")

    report = prune_scene_cache(cache, max_bytes=10**9, max_age_days=7, keep=[keep_mp4])

    assert not old_tmp.exists()
    assert fresh_tmp.exists()
    assert keep_mp4.exists()
    assert keep_receipt.exists()  # paired with kept mp4
    assert not old_mp4.exists()
    assert not old_receipt.exists()
    assert unrelated.exists()
    assert report["deleted"] >= 3
    assert report["kept"] >= 2


def test_prune_scene_cache_enforces_max_bytes_oldest_first(tmp_path):
    from src.code_video_sequence import prune_scene_cache
    cache = tmp_path / "cache"
    cache.mkdir()
    a = cache / "a.mp4"
    b = cache / "b.mp4"
    c = cache / "c.mp4"
    a.write_bytes(b"a" * 100)
    b.write_bytes(b"b" * 100)
    c.write_bytes(b"c" * 100)
    # ages: a oldest, c newest
    os.utime(a, (10, 10))
    os.utime(b, (20, 20))
    os.utime(c, (30, 30))
    report = prune_scene_cache(cache, max_bytes=150, max_age_days=None, keep=[])
    # should evict oldest until <= 150 bytes remain
    assert not a.exists()
    assert c.exists()
    remaining = list(cache.glob("*.mp4"))
    total = sum(p.stat().st_size for p in remaining)
    assert total <= 150
    assert report["deleted"] >= 1


def test_prune_scene_cache_noop_for_missing_dir(tmp_path):
    from src.code_video_sequence import prune_scene_cache
    report = prune_scene_cache(tmp_path / "missing")
    assert report == {"deleted": 0, "freed_bytes": 0, "kept": 0}

def test_assemble_writes_failure_report_on_error(tmp_path, monkeypatch):
    from src import code_video_sequence as seq
    monkeypatch.setattr(seq, "probe_streams", lambda p: {"has_audio": False, "duration_seconds": 0})
    out = tmp_path / "out.mp4"
    with pytest.raises(ValueError, match="no audio"):
        seq.assemble([scene()], tmp_path/"n.wav", out, tmp_path/"cache")
    report = json.loads(out.with_name("out.failure.json").read_text(encoding="utf-8"))
    assert report["status"] == "FAILED"
    assert report["error_type"] == "ValueError"
    assert report["error_category"] == "validation"
    assert report["recoverable"] is False
    assert "suggested_action" in report

def test_prune_scene_cache_dry_run_does_not_delete(tmp_path):
    from src import code_video_sequence as seq
    old = tmp_path / "old.mp4"
    old.write_bytes(b"0123456789")
    os.utime(old, (0, 0))
    report = seq.prune_scene_cache(tmp_path, max_age_days=1, max_bytes=1, dry_run=True)
    assert report["deleted"] == 1
    assert old.exists()


def test_prune_scene_cache_script_runs(tmp_path):
    from pathlib import Path as _Path
    import sys as _sys
    old = tmp_path / "old.mp4"
    old.write_bytes(b"0123456789")
    os.utime(old, (0, 0))
    root = _Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(root)}
    proc = subprocess.run([_sys.executable, str(root / "scripts/prune_scene_cache.py"), "--cache-dir", str(tmp_path), "--max-age-days", "0", "--max-gb", "0.000001"], capture_output=True, text=True, env=env, timeout=30)
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["cache_dir"] == str(tmp_path)
    assert report["dry_run"] is False
    assert not old.exists()


def test_auto_prune_uses_shared_keys_for_planned_scenes(tmp_path, monkeypatch):
    """STUDIO_SCENE_CACHE_AUTO_PRUNE=1 must derive keep-set keys with the same
    helper as the cache lookup (the old inline block referenced an undefined
    _cache_key and iterated the pre-planned scenes, silently wiping the
    keep-set)."""
    import subprocess as _sp
    from src import code_video_sequence as seq
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    audio = tmp_path / "narration.wav"
    _sp.run([ffmpeg_bin(), "-v", "error", "-f", "lavfi",
             "-i", "sine=frequency=440:duration=2", str(audio)],
            check=True, timeout=30)
    cache = tmp_path / "cache"
    output = tmp_path / "final.mp4"
    captured = {}
    real_prune = seq.prune_scene_cache

    def spy_prune(cache_dir, **kwargs):
        captured.update(kwargs)
        return real_prune(cache_dir, **{k: v for k, v in kwargs.items()
                                        if k != "keep"}, dry_run=True)

    monkeypatch.setattr(seq, "prune_scene_cache", spy_prune)
    monkeypatch.setenv("STUDIO_SCENE_CACHE_AUTO_PRUNE", "1")
    assemble([scene(), scene("bars")], audio, output, cache)
    assert "keep" in captured, "auto-prune keep-set was never computed"
    keep = captured["keep"]
    clips = list(cache.glob("*.mp4"))
    assert len(clips) == 2
    # Every rendered clip's cache file must be in the keep-set, or pruning
    # would delete freshly rendered scenes.
    for clip in clips:
        assert clip.resolve() in keep, f"{clip.name} missing from prune keep-set"
