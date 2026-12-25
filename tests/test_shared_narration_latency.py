import array
import shutil
import subprocess

import pytest

from core.audio_production import narration_cleanup_filter
from core.ffmpeg_utils import ffmpeg_bin


def test_clean_synthetic_voice_has_no_adaptive_fft_denoiser():
    assert "afftdn" not in narration_cleanup_filter()


def test_shared_cleanup_preserves_impulse_timing_and_duration():
    if not shutil.which(ffmpeg_bin()):
        pytest.skip("FFmpeg unavailable")
    samples = array.array("f", [0.0] * 48000)
    samples[12000] = 0.8
    result = subprocess.run(
        [ffmpeg_bin(), "-v", "error", "-f", "f32le", "-ar", "48000",
         "-ac", "1", "-i", "pipe:0", "-af", narration_cleanup_filter(),
         "-f", "f32le", "pipe:1"],
        input=samples.tobytes(), capture_output=True, check=True, timeout=30,
    )
    output = array.array("f")
    output.frombytes(result.stdout)
    assert len(output) == len(samples)
    peak = max(range(len(output)), key=lambda i: abs(output[i]))
    assert abs(peak - 12000) <= 48
