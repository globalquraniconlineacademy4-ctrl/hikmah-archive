"""Generates 100% copyright-free natural ambient WAV files (zero music, zero instruments)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from engine.config import SFX_DIR


SAMPLE_RATE = 44100


def _write_wav(path: Path, samples: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = np.max(np.abs(samples)) or 1.0
    norm = (samples / peak) * 0.45
    pcm = np.int16(np.clip(norm, -1.0, 1.0) * 32767)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def _lowpass_noise(duration_sec: int, alpha: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    white = rng.standard_normal(SAMPLE_RATE * duration_sec)
    out = np.zeros_like(white)
    prev = 0.0
    for i in range(len(white)):
        prev = prev + alpha * (white[i] - prev)
        out[i] = prev
    return out


def main() -> None:
    dur = 18
    t = np.linspace(0, dur, SAMPLE_RATE * dur, endpoint=False)

    # 1. Desert / gentle wind
    wind_mod = 0.55 + 0.45 * np.sin(2 * np.pi * 0.11 * t)
    wind = _lowpass_noise(dur, 0.015, seed=101) * wind_mod
    _write_wav(SFX_DIR / "wind" / "desert_wind.wav", wind)

    # 2. Soft rain
    rain = _lowpass_noise(dur, 0.09, seed=202)
    _write_wav(SFX_DIR / "rain" / "soft_rain.wav", rain)

    # 3. Calm ocean waves
    wave_env = 0.4 + 0.6 * (0.5 + 0.5 * np.sin(2 * np.pi * 0.14 * t))
    ocean = _lowpass_noise(dur, 0.025, seed=303) * wave_env
    _write_wav(SFX_DIR / "ocean" / "calm_ocean.wav", ocean)

    # 4. Night / cosmic quiet air ambience (non-musical deep air)
    space = _lowpass_noise(dur, 0.008, seed=404)
    _write_wav(SFX_DIR / "space" / "night_ambience.wav", space)

    # 5. Subtle air whoosh
    w_dur = 2
    wt = np.linspace(0, w_dur, SAMPLE_RATE * w_dur, endpoint=False)
    whoosh_env = np.sin(np.pi * wt / w_dur) ** 2
    whoosh = _lowpass_noise(w_dur, 0.06, seed=505) * whoosh_env
    _write_wav(SFX_DIR / "whoosh" / "air_whoosh.wav", whoosh)

    print(f"Generated 5 copyright-free natural ambient WAV files in {SFX_DIR}")


if __name__ == "__main__":
    main()
