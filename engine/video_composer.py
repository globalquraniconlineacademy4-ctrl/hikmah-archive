"""FFmpeg video composer with 4 Ken Burns zoompan presets, per-language variation, watermark, and ASS burn-in."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict, List

from engine.config import BASE_DIR, FORMAT_SPECS, WATERMARK_TEXT, resolve_font_for_language


KEN_BURNS_PRESETS = [
    # 0: Smooth center zoom-in
    "zoompan=z='min(zoom+{zstep_in},1.16)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}",
    # 1: Gentle zoom-out from 1.15
    "zoompan=z='if(lte(zoom,1.0),1.15,max(1.0,zoom-{zstep_out}))':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}",
    # 2: Slow pan left-to-right with subtle zoom
    "zoompan=z='1.10':x='(iw-iw/zoom)*on/{frames}':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps}",
    # 3: Slow pan top-to-bottom with subtle zoom
    "zoompan=z='1.10':x='iw/2-(iw/zoom/2)':y='(ih-ih/zoom)*on/{frames}':d={frames}:s={w}x{h}:fps={fps}",
]


class VideoComposer:
    """Renders final MP4 with Ken Burns motion, watermark, ASS subtitles, and -14 LUFS audio."""

    def compose_video(
        self,
        lang_code: str,
        mode: str,
        scene_visuals: Dict[int, Path],
        scene_timings: List[Dict],
        mixed_audio: Path,
        ass_path: Path,
        out_mp4: Path,
        work_dir: Path,
    ) -> Path:
        spec = FORMAT_SPECS[mode]
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        clips_dir = work_dir / f"clips_{lang_code}"
        clips_dir.mkdir(parents=True, exist_ok=True)

        lang_offset = sum(ord(c) for c in lang_code) % len(KEN_BURNS_PRESETS)
        clip_paths: List[Path] = []
        segment_durations: List[float] = []

        # Split scenes > 3.5s into 2.5-3.5s segments so motion/visual shifts every 2.5-3.5s
        raw_segments: List[tuple[int, float, int]] = []
        for idx, timing in enumerate(scene_timings):
            sn = int(timing["scene_number"])
            dur = max(1.0, float(timing["duration_sec"]))
            if dur <= 3.5:
                preset = (idx + lang_offset) % len(KEN_BURNS_PRESETS)
                if idx == len(scene_timings) - 1 and len(scene_timings) >= 3:
                    # Ensure closing segment never mirrors opening or previous preset
                    first_p = lang_offset % len(KEN_BURNS_PRESETS)
                    prev_p = raw_segments[-1][2] if raw_segments else -1
                    while preset in (first_p, prev_p):
                        preset = (preset + 1) % len(KEN_BURNS_PRESETS)
                raw_segments.append((sn, dur, preset))
            else:
                n_parts = max(2, int(round(dur / 3.0)))
                part_dur = max(2.5, min(3.5, dur / n_parts)) if dur / n_parts >= 2.5 else dur / n_parts
                for p_idx in range(n_parts):
                    preset = (idx + p_idx + lang_offset) % len(KEN_BURNS_PRESETS)
                    raw_segments.append((sn, dur / n_parts, preset))

        use_xfade = 1 < len(raw_segments) <= 24
        for seg_idx, (sn, dur, preset_idx) in enumerate(raw_segments):
            clip_dur = dur + (0.35 if (use_xfade and seg_idx < len(raw_segments) - 1) else 0.0)
            frames = max(spec.fps, int(round(clip_dur * spec.fps)))
            img_path = scene_visuals[sn]
            zstep_in = f"{0.0008 * 30.0 / spec.fps:.6f}"
            zstep_out = f"{0.0007 * 30.0 / spec.fps:.6f}"
            zp = KEN_BURNS_PRESETS[preset_idx].format(
                frames=frames,
                w=spec.width,
                h=spec.height,
                fps=spec.fps,
                zstep_in=zstep_in,
                zstep_out=zstep_out,
            )

            fade_filter = ""
            if not use_xfade and dur > 1.0:
                fade_out_st = max(0.3, dur - 0.22)
                fade_filter = f",fade=t=in:st=0:d=0.22,fade=t=out:st={fade_out_st:.3f}:d=0.22"

            clip_path = clips_dir / f"clip_{seg_idx:04d}.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-loop",
                    "1",
                    "-i",
                    str(img_path),
                    "-vf",
                    f"scale={spec.width * 2}:{spec.height * 2}:force_original_aspect_ratio=increase,"
                    f"crop={spec.width * 2}:{spec.height * 2},{zp}{fade_filter},format=yuv420p",
                    "-t",
                    f"{clip_dur:.3f}",
                    "-r",
                    str(spec.fps),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "21",
                    "-an",
                    str(clip_path),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            clip_paths.append(clip_path)
            segment_durations.append(dur)

        raw_video = clips_dir / f"raw_{lang_code}.mp4"
        concat_txt = clips_dir / "concat.txt"

        if use_xfade:
            # Smooth xfade crossfade transitions
            xf_inputs: List[str] = []
            for cp in clip_paths:
                xf_inputs.extend(["-i", str(cp)])
            xf_filters: List[str] = []
            prev_lbl = "0:v"
            cum_offset = 0.0
            for i in range(1, len(clip_paths)):
                cum_offset += max(0.65, segment_durations[i - 1])
                out_lbl = "vxf" if i == len(clip_paths) - 1 else f"x{i}"
                xf_filters.append(
                    f"[{prev_lbl}][{i}:v]xfade=transition=fade:duration=0.35:offset={cum_offset:.3f}[{out_lbl}]"
                )
                prev_lbl = out_lbl
            subprocess.run(
                ["ffmpeg", "-y"]
                + xf_inputs
                + [
                    "-filter_complex",
                    ";".join(xf_filters),
                    "-map",
                    "[vxf]",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "20",
                    "-pix_fmt",
                    "yuv420p",
                    str(raw_video),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            with open(concat_txt, "w", encoding="utf-8") as f:
                for cp in clip_paths:
                    safe_p = str(cp.resolve()).replace("'", "'\\''")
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
                    str(concat_txt),
                    "-c",
                    "copy",
                    str(raw_video),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        # Escape paths for FFmpeg subtitles/drawtext filter on Windows & Linux
        ass_escaped = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
        watermark_png = BASE_DIR / "assets" / "watermark.png"

        if watermark_png.is_file():
            wm_size = 110 if spec.is_short else 120
            wm_pos = f"W-w-36:H-h-140" if spec.is_short else "W-w-44:36"
            filter_complex = (
                f"[0:v]vignette=PI/5,subtitles='{ass_escaped}'[subv];"
                f"[2:v]scale={wm_size}:{wm_size},format=rgba,colorchannelmixer=aa=0.68[wm];"
                f"[subv][wm]overlay={wm_pos}[vout]"
            )
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(raw_video),
                "-i",
                str(mixed_audio),
                "-i",
                str(watermark_png),
                "-filter_complex",
                filter_complex,
                "-map",
                "[vout]",
                "-map",
                "1:a",
            ]
        else:
            font_info = resolve_font_for_language("en", bold=True)
            wm_font = font_info["path"]
            wm_font_arg = f":fontfile='{wm_font.replace(chr(92), '/').replace(':', chr(92) + ':')}'" if wm_font else ""
            wm_y = "h-120" if spec.is_short else "44"
            wm_x = "w-tw-48"
            vf_chain = (
                f"subtitles='{ass_escaped}',"
                f"drawtext=text='{WATERMARK_TEXT}'{wm_font_arg}:fontsize=30:"
                f"fontcolor=0xD4AF37@0.72:x={wm_x}:y={wm_y}:shadowcolor=0x0A1128@0.8:shadowx=2:shadowy=2"
            )
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(raw_video),
                "-i",
                str(mixed_audio),
                "-vf",
                vf_chain,
            ]

        subprocess.run(
            cmd
            + [
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        # Cleanup intermediate clip files immediately to save runner disk space
        for cp in clip_paths:
            cp.unlink(missing_ok=True)
        raw_video.unlink(missing_ok=True)
        concat_txt.unlink(missing_ok=True)
        return out_mp4
