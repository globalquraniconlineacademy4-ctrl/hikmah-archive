"""100% Copyright-Free Ambient Audio Mixer (STRICTLY ZERO MUSIC / ZERO INSTRUMENTS, -14 LUFS)."""

from __future__ import annotations

import random
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from engine.config import SFX_DIR


SFX_CATEGORIES = ("wind", "rain", "ocean", "space", "whoosh")


def _ffprobe_duration(path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL).strip()
    return float(out)


class AudioMixer:
    """Mixes voiceover with natural ambient SFX (zero music/instruments) and normalizes to -14 LUFS."""

    def _pick_sfx_file(self, category: str) -> Optional[Path]:
        cat = category if category in SFX_CATEGORIES else "wind"
        folder = SFX_DIR / cat
        candidates = list(folder.glob("*.wav")) if folder.exists() else []
        if not candidates:
            for fallback_cat in SFX_CATEGORIES:
                fb = list((SFX_DIR / fallback_cat).glob("*.wav"))
                if fb:
                    candidates = fb
                    break
        return random.choice(candidates) if candidates else None

    def mix_voice_and_ambience(
        self,
        voice_mp3: Path,
        scenes: List[Dict],
        total_duration_sec: float,
        out_audio: Path,
    ) -> Path:
        out_audio.parent.mkdir(parents=True, exist_ok=True)
        dominant_cat = scenes[0].get("ambient_sfx", "wind") if scenes else "wind"
        if dominant_cat == "whoosh":
            dominant_cat = "wind"
        sfx_path = self._pick_sfx_file(dominant_cat)

        if not sfx_path:
            # Normalize voiceover alone to -14 LUFS
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(voice_mp3),
                    "-af",
                    "loudnorm=I=-14:TP=-1.5:LRA=11",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    str(out_audio),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return out_audio

        sfx_dur = max(1.0, _ffprobe_duration(sfx_path))
        ss_offset = random.uniform(0.0, max(0.0, sfx_dur - 4.0)) if sfx_dur > 5.0 else 0.0
        fade_out_start = max(0.5, total_duration_sec - 1.5)

        filter_complex = (
            f"[1:a]aloop=loop=-1:size=2e+09,atrim=0:{total_duration_sec:.3f},"
            f"afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out_start:.3f}:d=1.5,"
            f"volume=0.09[amb];"
            f"[0:a]volume=1.0[vox];"
            f"[vox][amb]amix=inputs=2:duration=first:dropout_transition=2,"
            f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        )

        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(voice_mp3),
                "-ss",
                f"{ss_offset:.2f}",
                "-i",
                str(sfx_path),
                "-filter_complex",
                filter_complex,
                "-map",
                "[aout]",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(out_audio),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return out_audio
