"""Multi-threaded 14-platform video factory pipeline with temp & disk cleanup."""

from __future__ import annotations

import os
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict

from engine.audio_mixer import AudioMixer
from engine.config import OUTPUT_DIR, TEMP_DIR, ensure_runtime_dirs, get_channels
from engine.db import DatabaseManager
from engine.media_fetcher import MediaFetcher
from engine.publisher import Publisher
from engine.script_generator import ScriptGenerator
from engine.thumbnail_generator import ThumbnailGenerator
from engine.video_composer import VideoComposer
from engine.voice_synthesizer import VoiceSynthesizer


class VideoFactoryPipeline:
    """Orchestrates end-to-end generation, rendering, scheduling, and cleanup."""

    def __init__(self) -> None:
        ensure_runtime_dirs()
        self.db = DatabaseManager()
        self.script_gen = ScriptGenerator()
        self.voice_synth = VoiceSynthesizer()
        self.media_fetcher = MediaFetcher(self.db)
        self.thumb_gen = ThumbnailGenerator(self.media_fetcher)
        self.audio_mixer = AudioMixer()
        self.composer = VideoComposer()
        self.publisher = Publisher()

    def _process_language(
        self,
        lang_code: str,
        mode: str,
        master: Dict,
        scene_visuals: Dict[int, Path],
        thumb_base: Path,
        work_dir: Path,
        run_id: str,
        target_platform: str,
        publish_at: datetime,
    ) -> Dict:
        loc = self.script_gen.localize_script(master, lang_code, mode)
        lang_work = work_dir / lang_code
        lang_work.mkdir(parents=True, exist_ok=True)

        voice_res = self.voice_synth.synthesize_scenes(
            loc["scenes"],
            lang_code,
            mode,
            lang_work,
            hook_banner=loc.get("hook_banner", ""),
        )
        mixed_audio = lang_work / f"mixed_{lang_code}.m4a"
        self.audio_mixer.mix_voice_and_ambience(
            voice_res["audio_path"],
            loc["scenes"],
            voice_res["duration_sec"],
            mixed_audio,
            scene_timings=voice_res["scene_timings"],
        )

        out_mp4 = OUTPUT_DIR / f"{run_id}_{mode}_{lang_code}.mp4"
        self.composer.compose_video(
            lang_code=lang_code,
            mode=mode,
            scene_visuals=scene_visuals,
            scene_timings=voice_res["scene_timings"],
            mixed_audio=mixed_audio,
            ass_path=voice_res["ass_path"],
            out_mp4=out_mp4,
            work_dir=lang_work,
        )

        thumb_out = OUTPUT_DIR / f"{run_id}_{mode}_{lang_code}_thumb.jpg"
        self.thumb_gen.render_localized_thumbnail(
            base_plate=thumb_base,
            headline=loc["thumbnail_headline"],
            lang_code=lang_code,
            out_path=thumb_out,
        )

        # Pre-upload validation: non-empty MP4 & Shorts <= 80s
        if not out_mp4.is_file() or out_mp4.stat().st_size <= 0:
            raise RuntimeError(f"Rendered MP4 missing or empty: {out_mp4}")
        if mode == "short" and voice_res["duration_sec"] > 80.0:
            raise RuntimeError(
                f"Short duration {voice_res['duration_sec']:.1f}s exceeds 80s limit for {lang_code}"
            )

        yt_id, yt_url, yt_err = None, None, ""
        fb_id, fb_url, fb_err = None, None, ""

        if target_platform in ("all", "youtube"):
            try:
                yt_id, yt_url = self.publisher.publish_youtube(
                    lang_code=lang_code,
                    mode=mode,
                    video_path=out_mp4,
                    thumb_path=thumb_out,
                    title=loc["title"],
                    description=loc["description"],
                    tags=loc["tags"],
                    publish_at=publish_at,
                    hashtags=loc.get("hashtags"),
                )
            except Exception as exc:
                yt_err = str(exc)[:120]
                print(f"[Pipeline:{lang_code}] YouTube publish error: {exc}")
                self.db.log_activity(run_id, "ERROR", f"yt_{lang_code}", yt_err)

        if target_platform in ("all", "facebook"):
            try:
                fb_id, fb_url = self.publisher.publish_facebook(
                    lang_code=lang_code,
                    mode=mode,
                    video_path=out_mp4,
                    title=loc["title"],
                    description=loc["description"],
                    publish_at=publish_at,
                    hashtags=loc.get("hashtags"),
                    thumb_path=thumb_out,
                )
            except Exception as exc:
                fb_err = str(exc)[:120]
                print(f"[Pipeline:{lang_code}] Facebook publish error: {exc}")
                self.db.log_activity(run_id, "ERROR", f"fb_{lang_code}", fb_err)

        ch = get_channels("all")[lang_code]
        self.db.record_video(
            {
                "run_id": run_id,
                "topic_key": master["topic_key"],
                "language_code": lang_code,
                "region": ch["region"],
                "video_mode": mode,
                "title": loc["title"],
                "duration_sec": voice_res["duration_sec"],
                "youtube_video_id": yt_id,
                "youtube_url": yt_url,
                "youtube_publish_at": publish_at.isoformat() if yt_id else None,
                "facebook_video_id": fb_id,
                "facebook_url": fb_url,
                "facebook_publish_at": publish_at.isoformat() if fb_id else None,
                "status": "scheduled" if (yt_id or fb_id) else "rendered_only",
            }
        )

        # Enqueue for Auto First Comment (will be deleted once YT & FB are commented)
        if yt_id or fb_id:
            with self.db._lock:
                local = self.db._read_local()
                q = local.setdefault("pending_first_comments", [])
                q.append(
                    {
                        "language_code": lang_code,
                        "topic_key": master["topic_key"],
                        "title": loc["title"],
                        "youtube_video_id": yt_id,
                        "youtube_publish_at": publish_at.isoformat() if yt_id else None,
                        "facebook_video_id": fb_id,
                        "facebook_publish_at": publish_at.isoformat() if fb_id else None,
                    }
                )
                self.db._write_local(local)

        # Clean up large rendered MP4 & temp files after upload
        out_mp4.unlink(missing_ok=True)
        thumb_out.unlink(missing_ok=True)
        shutil.rmtree(lang_work, ignore_errors=True)

        return {
            "language_code": lang_code,
            "title": loc["title"],
            "duration_sec": voice_res["duration_sec"],
            "publish_at": publish_at,
            "youtube_id": yt_id,
            "youtube_url": yt_url,
            "youtube_error": yt_err,
            "facebook_id": fb_id,
            "facebook_url": fb_url,
            "facebook_error": fb_err,
        }

    def run(
        self,
        mode: str = "short",
        region: str = "all",
        custom_topic: str = "",
        target_platform: str = "all",
        slot: str = "",
    ) -> Dict[str, dict]:
        run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        lock_key = f"hikmah_{mode}_{region}"
        if not self.db.acquire_job_lock(lock_key, run_id):
            print(f"[Pipeline] Active job lock exists for {lock_key}; exiting cleanly.")
            return {}

        work_dir = TEMP_DIR / run_id
        work_dir.mkdir(parents=True, exist_ok=True)
        results: Dict[str, dict] = {}

        try:
            used_topics = self.db.get_used_topics()
            master = self.script_gen.generate_master_topic_and_script(
                mode=mode,
                used_topics=used_topics,
                custom_topic=custom_topic,
            )
            self.db.record_used_topic(
                topic_key=master["topic_key"],
                topic_title=master["topic_title"],
                category=master.get("category", "Islamic History"),
                video_mode=mode,
            )
            self.db.log_activity(run_id, "INFO", "pipeline", f"Generated topic: {master['topic_title']}")

            scene_visuals = self.media_fetcher.fetch_scene_visuals(master["scenes"], mode, work_dir)
            thumb_base = self.thumb_gen.generate_base_plate(
                master.get("thumbnail_prompt", master["scenes"][0]["visual_prompt"]),
                work_dir / "thumb_base.jpg",
            )

            channels = get_channels(region)
            max_workers = int(os.getenv("PIPELINE_WORKERS", "3"))

            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = {
                    pool.submit(
                        self._process_language,
                        lang,
                        mode,
                        master,
                        scene_visuals,
                        thumb_base,
                        work_dir,
                        run_id,
                        target_platform,
                        self.publisher.compute_publish_time(mode, lang, slot_name=slot),
                    ): lang
                    for lang in channels.keys()
                }
                for fut in as_completed(futures):
                    lang = futures[fut]
                    try:
                        results[lang] = fut.result()
                    except Exception as exc:
                        print(f"[Pipeline:{lang}] Fatal language error: {exc}")
                        self.db.log_activity(run_id, "ERROR", f"lang_{lang}", str(exc))
                        results[lang] = {
                            "language_code": lang,
                            "fatal_error": str(exc)[:120],
                        }

            en_title = (results.get("en") or {}).get("title") or master["topic_title"]
            durations = [r["duration_sec"] for r in results.values() if r.get("duration_sec")]
            avg_dur = sum(durations) / len(durations) if durations else 0.0
            self.publisher.send_telegram_summary(
                run_id,
                mode,
                master["topic_title"],
                results,
                slot_name=slot,
                master_title=en_title,
                avg_duration_sec=avg_dur,
            )
        except Exception as exc:
            self.db.log_activity(run_id, "ERROR", "pipeline_fatal", str(exc))
            self.publisher.send_telegram_error(mode, str(exc))
            raise
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
            self.db.release_job_lock(lock_key, run_id)

        return results
