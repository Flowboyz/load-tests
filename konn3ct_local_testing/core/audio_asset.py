"""Synthetic WAV audio fixture generator for Chromium fake audio capture."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Optional

import numpy as np

DEFAULT_WAV_PATH = Path(__file__).resolve().parent.parent / "reports" / ".cache" / "synthetic_speech_tone.wav"


def ensure_synthetic_wav(path: Optional[Path | str] = None, duration_s: float = 10.0, sample_rate: int = 48000) -> str:
    """Generates a deterministic 48kHz PCM WAV with speech-like cadence for Chromium WebRTC capture."""
    target = Path(path) if path else DEFAULT_WAV_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size > 1000:
        return str(target)

    total_samples = int(duration_s * sample_rate)
    t = np.arange(total_samples, dtype=np.float32) / float(sample_rate)

    # Multi-harmonic speech-band carrier (280 Hz + 560 Hz + 840 Hz) gated by ~0.7s syllables
    envelope = (np.sin(2 * np.pi * 1.3 * t) > -0.35).astype(np.float32)
    wave_f = (
        0.45 * np.sin(2 * np.pi * 280.0 * t)
        + 0.25 * np.sin(2 * np.pi * 560.0 * t)
        + 0.15 * np.sin(2 * np.pi * 840.0 * t)
    ) * envelope
    pcm = np.clip(wave_f * 18000.0, -32767, 32767).astype(np.int16)

    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())

    return str(target)
