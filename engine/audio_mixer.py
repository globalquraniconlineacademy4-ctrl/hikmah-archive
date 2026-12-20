"""100% Copyright-Free Ambient Audio Mixer (STRICTLY ZERO MUSIC / ZERO INSTRUMENTS, -14 LUFS)."""

from __future__ import annotations

import random
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from engine.config import SFX_DIR


SFX_CATEGORIES = ("wind", "rain", "ocean", "space", "whoosh")


def _ffprobe_duration(path: Path) -> float:
    try:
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
    except FileNotFoundError:
        proc = subprocess.run(["ffmpeg", "-i", str(path)], capture_output=True, text=True)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
        if not m:
            raise
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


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
        scene_timings: Optional[List[Dict]] = None,
    ) -> Path:
        out_audio.parent.mkdir(parents=True, exist_ok=True)
        dominant_cat = scenes[0].get("ambient_sfx", "wind") if scenes else "wind"
        if dominant_cat == "whoosh":
            dominant_cat = "wind"
        sfx_path = self._pick_sfx_file(dominant_cat)
        whoosh_path = self._pick_sfx_file("whoosh")

        if not sfx_path:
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

        inputs = ["-i", str(voice_mp3), "-ss", f"{ss_offset:.2f}", "-i", str(sfx_path)]
        filter_parts = [
            f"[1:a]aloop=loop=-1:size=2e+09,atrim=0:{total_duration_sec:.3f},"
            f"afade=t=in:st=0:d=1.2,afade=t=out:st={fade_out_start:.3f}:d=1.5,"
            f"volume=0.09[amb]",
            "[0:a]volume=1.0[vox]",
        ]
        mix_labels = ["[vox]", "[amb]"]

        # Add subtle air whoosh SFX at scene transitions (up to 14 transitions)
        if whoosh_path and scene_timings and len(scene_timings) > 1:
            trans_times = [
                max(0.1, float(st["start_sec"]) - 0.2)
                for st in scene_timings[1:15]
                if float(st["start_sec"]) < total_duration_sec - 0.5
            ]
            for idx, ts in enumerate(trans_times):
                in_idx = 2 + idx
                inputs.extend(["-i", str(whoosh_path)])
                delay_ms = int(round(ts * 1000.0))
                lbl = f"w{idx}"
                filter_parts.append(f"[{in_idx}:a]adelay={delay_ms}|{delay_ms},volume=0.20[{lbl}]")
                mix_labels.append(f"[{lbl}]")

        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=2:normalize=0,"
            f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        )

        subprocess.run(
            ["ffmpeg", "-y"]
            + inputs
            + [
                "-filter_complex",
                ";".join(filter_parts),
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
