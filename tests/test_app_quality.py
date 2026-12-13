import os
import sys

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import have_ffmpeg, write_wav  # noqa: E402

from app.api.safety import UnsafeError, audio_quality, normalise_audio  # noqa: E402


def test_good_take(tmp_path):
    q = audio_quality(write_wav(tmp_path / "a.wav", 1.5, 0.5))
    assert q["warnings"] == [] and abs(q["duration"] - 1.5) < 0.01


def test_silent(tmp_path):
    assert "silent" in audio_quality(write_wav(tmp_path / "s.wav", 1.0, 0.005))["warnings"]


def test_clipped(tmp_path):
    assert "clipped" in audio_quality(write_wav(tmp_path / "c.wav", 1.0, 0.9, clip=True))["warnings"]


def test_too_short_and_long(tmp_path):
    assert "too_short" in audio_quality(write_wav(tmp_path / "x.wav", 0.1))["warnings"]
    assert "too_long" in audio_quality(write_wav(tmp_path / "y.wav", 21, sr=8000))["warnings"]


@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg missing")
def test_normalise_to_44k_mono_16bit(tmp_path):
    src = tmp_path / "in.wav"
    t = np.arange(22050) / 22050
    sf.write(src, np.stack([np.sin(2 * np.pi * 300 * t)] * 2, axis=1) * 0.3, 22050, subtype="FLOAT")
    out = normalise_audio(src, tmp_path / "out.wav")
    info = sf.info(out)
    assert (info.samplerate, info.channels, info.subtype) == (44100, 1, "PCM_16")


@pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg missing")
def test_normalise_rejects_garbage(tmp_path):
    p = tmp_path / "bad.mp3"
    p.write_bytes(b"definitely not audio" * 10)
    with pytest.raises(UnsafeError):
        normalise_audio(p, tmp_path / "o.wav")
