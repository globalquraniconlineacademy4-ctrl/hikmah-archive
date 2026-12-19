"""Edge-TTS voiceover engine with 2400-char chunking, WordBoundary timestamps, speed calibration, and ASS subtitles."""

from __future__ import annotations

import asyncio
import math
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Tuple

import edge_tts

from engine.config import FORMAT_SPECS, get_channels, resolve_font_for_language


def _ffprobe_duration(audio_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL).strip()
    return float(out)


def _split_sentence_safe(text: str, max_chars: int = 2400) -> List[str]:
    """Split long narration into <= 2400-char chunks at sentence boundaries."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_chars:
        return [text] if text else []

    sentences = re.split(r"(?<=[.!?。！？])\s+", text)
    chunks: List[str] = []
    current = ""
    for sent in sentences:
        if len(sent) > max_chars:
            # Hard split very long unpunctuated sentence
            for i in range(0, len(sent), max_chars):
                part = sent[i : i + max_chars].strip()
                if part:
                    if current:
                        chunks.append(current)
                        current = ""
                    chunks.append(part)
            continue
        if len(current) + len(sent) + 1 <= max_chars:
            current = f"{current} {sent}".strip()
        else:
            if current:
                chunks.append(current)
            current = sent
    if current:
        chunks.append(current)
    return chunks


def _rate_str(pct: int) -> str:
    pct = max(-18, min(22, pct))
    return f"+{pct}%" if pct >= 0 else f"{pct}%"


async def _synthesize_chunk(
    text: str,
    voice: str,
    rate: str,
    out_mp3: Path,
) -> Tuple[List[Dict], float]:
    """Synthesize a single <=2400-char chunk and collect WordBoundary millisecond events."""
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    words: List[Dict] = []
    with open(out_mp3, "wb") as f:
        async for chunk in communicate.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                f.write(chunk["data"])
            elif ctype == "WordBoundary":
                # edge-tts offsets/durations are in 100-nanosecond ticks (10,000 ticks = 1 ms)
                offset_ms = float(chunk.get("offset", 0)) / 10000.0
                dur_ms = float(chunk.get("duration", 0)) / 10000.0
                words.append(
                    {
                        "text": chunk.get("text", ""),
                        "start_ms": offset_ms,
                        "end_ms": offset_ms + max(dur_ms, 80.0),
                    }
                )
    duration_sec = _ffprobe_duration(out_mp3)
    return words, duration_sec


def _concat_audio_files(parts: List[Path], out_mp3: Path) -> None:
    if len(parts) == 1:
        parts[0].replace(out_mp3)
        return
    list_file = out_mp3.with_suffix(".concat.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for p in parts:
            safe_p = str(p.resolve()).replace("'", "'\\''")
            f.write(f"file '{safe_p}'\n")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(out_mp3),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    list_file.unlink(missing_ok=True)


def _format_ass_time(ms: float) -> str:
    ms = max(0.0, ms)
    total_cs = int(round(ms / 10.0))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


class VoiceSynthesizer:
    """Synthesizes multi-chunk voiceover with automatic speed calibration and ASS subtitle generation."""

    def synthesize_scenes(
        self,
        scenes: List[Dict],
        lang_code: str,
        mode: str,
        work_dir: Path,
    ) -> Dict:
        spec = FORMAT_SPECS[mode]
        ch = get_channels("all")[lang_code]
        voice = ch["voice"]
        work_dir.mkdir(parents=True, exist_ok=True)

        full_text = " ".join(s["narration"].strip() for s in scenes if s.get("narration"))

        async def _run_pass(rate_pct: int) -> Tuple[Path, List[Dict], List[Dict], float]:
            rate = _rate_str(rate_pct)
            all_words: List[Dict] = []
            scene_timings: List[Dict] = []
            chunk_files: List[Path] = []
            elapsed_ms = 0.0
            chunk_idx = 0

            for scene in scenes:
                sn = int(scene["scene_number"])
                narration = scene["narration"].strip()
                scene_start_ms = elapsed_ms
                sub_chunks = _split_sentence_safe(narration, max_chars=2400)
                for sub in sub_chunks:
                    chunk_idx += 1
                    c_path = work_dir / f"chunk_{lang_code}_{rate_pct}_{chunk_idx}.mp3"
                    try:
                        words, dur_sec = await _synthesize_chunk(sub, voice, rate, c_path)
                    except Exception:
                        words, dur_sec = await _synthesize_chunk(sub, ch["voice_fallback"], rate, c_path)

                    for w in words:
                        all_words.append(
                            {
                                "text": w["text"],
                                "start_ms": w["start_ms"] + elapsed_ms,
                                "end_ms": w["end_ms"] + elapsed_ms,
                            }
                        )
                    elapsed_ms += dur_sec * 1000.0
                    chunk_files.append(c_path)

                scene_timings.append(
                    {
                        "scene_number": sn,
                        "start_sec": scene_start_ms / 1000.0,
                        "end_sec": elapsed_ms / 1000.0,
                        "duration_sec": max(1.0, (elapsed_ms - scene_start_ms) / 1000.0),
                    }
                )

            merged_mp3 = work_dir / f"voice_{lang_code}.mp3"
            _concat_audio_files(chunk_files, merged_mp3)
            for cf in chunk_files:
                if cf.exists() and cf != merged_mp3:
                    cf.unlink(missing_ok=True)
            total_sec = _ffprobe_duration(merged_mp3)
            return merged_mp3, all_words, scene_timings, total_sec

        # Pass 1: natural speed (0%)
        rate_pct = 0
        audio_path, words, scene_timings, total_sec = asyncio.run(_run_pass(rate_pct))

        # Speed auto-calibration (-18% to +22%) if outside target window
        if total_sec < spec.min_duration_sec or total_sec > spec.max_duration_sec:
            target = spec.target_duration_sec
            ratio = total_sec / max(target, 1.0)
            needed_pct = int(round((ratio - 1.0) * 100.0))
            needed_pct = max(-18, min(22, needed_pct))
            if abs(needed_pct) >= 3:
                print(
                    f"[Voice:{lang_code}] Duration {total_sec:.1f}s outside "
                    f"[{spec.min_duration_sec}-{spec.max_duration_sec}s]; recalibrating rate to {_rate_str(needed_pct)}"
                )
                audio_path, words, scene_timings, total_sec = asyncio.run(_run_pass(needed_pct))

        # Fallback word timestamps if edge-tts did not emit WordBoundary for a voice
        if not words and full_text:
            tokens = full_text.split()
            step_ms = (total_sec * 1000.0) / max(len(tokens), 1)
            for i, tok in enumerate(tokens):
                words.append(
                    {
                        "text": tok,
                        "start_ms": i * step_ms,
                        "end_ms": (i + 1) * step_ms,
                    }
                )

        ass_path = work_dir / f"subtitles_{lang_code}.ass"
        self.write_ass_subtitles(words, lang_code, mode, ass_path)

        return {
            "audio_path": audio_path,
            "ass_path": ass_path,
            "duration_sec": total_sec,
            "scene_timings": scene_timings,
            "word_count": len(words),
        }

    def write_ass_subtitles(self, words: List[Dict], lang_code: str, mode: str, out_ass: Path) -> None:
        spec = FORMAT_SPECS[mode]
        font_info = resolve_font_for_language(lang_code, bold=True)
        font_family = font_info["family"]

        if spec.is_short:
            font_size = 70 if lang_code not in ("ja", "ko") else 62
            margin_v = 340
            words_per_cue = 4 if lang_code not in ("ja", "ko") else 8
        else:
            font_size = 54 if lang_code not in ("ja", "ko") else 48
            margin_v = 95
            words_per_cue = 8 if lang_code not in ("ja", "ko") else 14

        # ASS colors are &HAABBGGRR (Antique Gold: #D4AF37 -> &H0037AFD4, Navy outline: #0A1128 -> &H0028110A)
        header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {spec.width}
PlayResY: {spec.height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_family},{font_size},&H00F0F6F8,&H0037AFD4,&H0028110A,&H80080D1E,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        events: List[str] = []
        for i in range(0, len(words), words_per_cue):
            group = words[i : i + words_per_cue]
            if not group:
                continue
            start_str = _format_ass_time(group[0]["start_ms"])
            end_str = _format_ass_time(max(group[-1]["end_ms"], group[0]["start_ms"] + 250))
            joiner = "" if lang_code in ("ja", "ko") else " "
            line_text = joiner.join(w["text"].strip() for w in group if w.get("text")).strip()
            line_text = line_text.replace("\n", " ").replace("{", "(").replace("}", ")")
            if line_text:
                events.append(f"Dialogue: 0,{start_str},{end_str},Default,,0,0,0,,{line_text}")

        with open(out_ass, "w", encoding="utf-8") as f:
            f.write(header + "\n".join(events) + "\n")
