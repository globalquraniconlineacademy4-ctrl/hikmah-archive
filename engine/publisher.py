"""14-Platform Publisher: YouTube Data API v3 + Facebook Graph API v21.0 + Telegram Summary."""

from __future__ import annotations

import html
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple
from zoneinfo import ZoneInfo

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from engine.config import BRAND_NAME, FORMAT_SPECS, NATIVE_PUBLISH_SLOTS, get_channels


GRAPH_VERSION = "v21.0"
GRAPH_BASE = f"https://graph.facebook.com/{GRAPH_VERSION}"
LANG_DISPLAY_ORDER = ["ja", "ko", "de", "fr", "es", "pt", "en"]


class Publisher:
    """Publishes and pre-schedules videos across 7 YouTube channels and 7 Facebook pages."""

    def __init__(self) -> None:
        self.yt_client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
        self.yt_client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
        self.tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.tg_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    def resolve_slot_name(self, mode: str, slot: str = "") -> str:
        if slot in ("short_1", "short_2", "long"):
            return slot
        if mode in ("medium", "deep_dive"):
            return "long"
        # Auto-pick based on current BST hour: 02:30 AM BST -> short_1; 07:30 AM BST -> short_2
        bst_hour = (datetime.now(timezone.utc) + timedelta(hours=6)).hour
        return "short_1" if bst_hour < 5 else "short_2"

    def compute_publish_time(
        self,
        mode: str,
        lang_code: str = "en",
        slot_name: str = "",
    ) -> datetime:
        """Compute exact IANA timezone Auto-DST publish time converted to UTC (advancing +1 day if passed/too close)."""
        resolved_slot = self.resolve_slot_name(mode, slot_name)
        cfg = NATIVE_PUBLISH_SLOTS.get(lang_code, NATIVE_PUBLISH_SLOTS["en"])
        tz = ZoneInfo(str(cfg["tz"]))
        hh, mm = cfg[resolved_slot]  # type: ignore[misc]

        now_utc = datetime.now(timezone.utc)
        now_local = now_utc.astimezone(tz)
        target_local = datetime(now_local.year, now_local.month, now_local.day, hh, mm, tzinfo=tz)

        # If today's slot is already past or < 25 min away, safely schedule for tomorrow's exact slot
        if target_local.astimezone(timezone.utc) < now_utc + timedelta(minutes=25):
            target_local = target_local + timedelta(days=1)

        return target_local.astimezone(timezone.utc)

    # ------------------------------------------------------------------
    # YouTube Data API v3
    # ------------------------------------------------------------------
    def _get_youtube_service(self, refresh_token: str):
        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=self.yt_client_id,
            client_secret=self.yt_client_secret,
            scopes=["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"],
        )
        creds.refresh(Request())
        return build("youtube", "v3", credentials=creds, cache_discovery=False)

    @staticmethod
    def _sanitize_yt_text(text: str) -> str:
        # YouTube Data API v3 rejects '<' and '>' in title/description
        return re.sub(r"[<>]+", "", text or "").strip()

    @staticmethod
    def _sanitize_yt_tags(raw_tags: list[str], max_total_chars: int = 500, max_items: int = 20) -> list[str]:
        seen: set[str] = set()
        clean: list[str] = []
        total_len = 0
        for t in raw_tags or []:
            tag = re.sub(r"[<>#]+", "", str(t)).strip()
            if not tag or tag.lower() in seen:
                continue
            # Account for quotes/comma overhead when tag contains spaces
            cost = len(tag) + (2 if " " in tag else 0) + (1 if clean else 0)
            if total_len + cost > max_total_chars or len(clean) >= max_items:
                break
            seen.add(tag.lower())
            clean.append(tag)
            total_len += cost
        return clean

    @staticmethod
    def _normalize_tag_key(tag: str) -> str:
        nfkd = unicodedata.normalize("NFKD", tag.lstrip("#").strip().lower())
        return "".join(ch for ch in nfkd if not unicodedata.combining(ch))

    def _format_facebook_caption(self, title: str, description: str, hashtags: list[str], max_len: int = 2000) -> Tuple[str, str]:
        """Strictly 3-part Facebook caption: 1-line title (no #) + 2-3 line body + 1 unique 4-5 hashtag block."""
        clean_title = re.sub(r"#[^\s#]+", "", title or "")
        clean_title = re.sub(r"(?i)#shorts?\b", "", clean_title)
        clean_title = " ".join(clean_title.split()).strip(" -|")[:140]

        clean_desc = re.sub(r"#[^\s#]+", "", description or "")
        clean_desc = re.sub(r"(?i)#shorts?\b", "", clean_desc)
        # Keep 1 short paragraph (max 2-3 lines / ~260 chars)
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", clean_desc) if p.strip()]
        short_body = " ".join((paragraphs[0] if paragraphs else clean_desc).split())
        if len(short_body) > 260:
            short_body = short_body[:257].rsplit(" ", 1)[0].rstrip(".,;:") + "..."

        seen_keys: set[str] = set()
        unique_tags: list[str] = []
        for raw in hashtags or []:
            t = raw.strip()
            if not t:
                continue
            if not t.startswith("#"):
                t = f"#{t}"
            key = self._normalize_tag_key(t)
            if not key or key in ("short", "shorts") or key in seen_keys:
                continue
            seen_keys.add(key)
            unique_tags.append(t)
            if len(unique_tags) >= 5:
                break

        tag_block = " ".join(unique_tags)
        parts = [p for p in (clean_title, short_body, tag_block) if p]
        full_caption = "\n\n".join(parts)[:max_len]
        body_with_tags = "\n\n".join([p for p in (short_body, tag_block) if p])[:4500]
        return clean_title, full_caption

    def _format_title_with_hashtags(self, title: str, hashtags: list[str], is_short: bool, max_len: int = 100) -> str:
        clean_title = self._sanitize_yt_text(" ".join((title or "").split()))
        norm_tags = [t if t.startswith("#") else f"#{t}" for t in (hashtags or []) if t.strip()]
        if is_short:
            if not any(t.lower() == "#shorts" for t in norm_tags):
                norm_tags.insert(0, "#Shorts")
            # Fit #Shorts + up to 3 native hashtags cleanly without cutting mid-word
            result = clean_title
            added = 0
            for tag in norm_tags:
                if added >= 4:
                    break
                if tag.lower() in result.lower():
                    continue
                candidate = f"{result} {tag}"
                if len(candidate) <= max_len:
                    result = candidate
                    added += 1
            return result[:max_len]
        return clean_title[:max_len]

    def _append_hashtags_to_description(
        self,
        description: str,
        hashtags: list[str],
        max_len: int = 4900,
        exclude_shorts: bool = False,
    ) -> str:
        seen: set[str] = set()
        clean_tags: list[str] = []
        for t in hashtags or []:
            tag = t.strip()
            if not tag:
                continue
            if not tag.startswith("#"):
                tag = f"#{tag}"
            low = tag.lower()
            if exclude_shorts and low in ("#shorts", "#short"):
                continue
            if low not in seen:
                seen.add(low)
                clean_tags.append(tag)

        desc = (description or "").strip()
        if exclude_shorts:
            desc = re.sub(r"(?i)(?:^|\s)#shorts?\b", "", desc).strip()

        # Cap to 5 unique hashtags total so posts never look cluttered
        clean_tags = clean_tags[:5]
        existing_in_desc = {m.lower() for m in re.findall(r"#[^\s#]+", desc)}
        missing_tags = [t for t in clean_tags if t.lower() not in existing_in_desc]
        max_to_add = max(0, 5 - len(existing_in_desc))
        missing_tags = missing_tags[:max_to_add]
        if missing_tags:
            tag_line = " ".join(missing_tags)
            desc = f"{desc}\n\n{tag_line}" if desc else tag_line
        return desc[:max_len]

    def publish_youtube(
        self,
        lang_code: str,
        mode: str,
        video_path: Path,
        thumb_path: Optional[Path],
        title: str,
        description: str,
        tags: list[str],
        publish_at: datetime,
        hashtags: Optional[list[str]] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        ch = get_channels("all")[lang_code]
        refresh_token = os.getenv(ch["youtube_token_env"], "").strip()
        if not refresh_token or not self.yt_client_id or not self.yt_client_secret:
            print(f"[YouTube:{lang_code}] Missing OAuth credentials; skipping YouTube upload.")
            return None, None

        service = self._get_youtube_service(refresh_token)
        spec = FORMAT_SPECS[mode]
        merged_tags = hashtags or ch.get("default_hashtags", [])

        final_title = self._format_title_with_hashtags(title, merged_tags, spec.is_short, max_len=100)
        final_desc = self._sanitize_yt_text(self._append_hashtags_to_description(description, merged_tags, max_len=4900))
        final_tags = self._sanitize_yt_tags(tags + [t.lstrip("#") for t in merged_tags], max_total_chars=500, max_items=20)

        body = {
            "snippet": {
                "title": final_title,
                "description": final_desc,
                "tags": final_tags,
                "categoryId": "27",  # Education
                "defaultLanguage": lang_code,
                "defaultAudioLanguage": lang_code,
            },
            "status": {
                "privacyStatus": "private",
                "publishAt": publish_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "selfDeclaredMadeForKids": False,
                "embeddable": True,
                "publicStatsViewable": True,
            },
        }

        media = MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
        req = service.videos().insert(part="snippet,status", body=body, media_body=media)
        response = None
        while response is None:
            _, response = req.next_chunk()

        vid_id = response.get("id")
        if vid_id and thumb_path and thumb_path.exists() and not spec.is_short:
            try:
                service.thumbnails().set(
                    videoId=vid_id,
                    media_body=MediaFileUpload(str(thumb_path), mimetype="image/jpeg"),
                ).execute()
            except Exception as exc:
                print(f"[YouTube:{lang_code}] Thumbnail upload warning: {exc}")

        url = f"https://www.youtube.com/shorts/{vid_id}" if spec.is_short else f"https://www.youtube.com/watch?v={vid_id}"
        print(f"[YouTube:{lang_code}] Scheduled: {url} at {body['status']['publishAt']}")
        return vid_id, url

    # ------------------------------------------------------------------
    # Facebook Graph API v21.0
    # ------------------------------------------------------------------
    def _resolve_fb_schedule(self, desired_dt: datetime) -> Tuple[bool, int]:
        """Ensure >= 15 min buffer before scheduled_publish_time."""
        now = datetime.now(timezone.utc)
        remaining_sec = (desired_dt - now).total_seconds()
        if remaining_sec < 15 * 60:
            desired_dt = now + timedelta(minutes=20)
        return True, int(desired_dt.timestamp())

    def publish_facebook(
        self,
        lang_code: str,
        mode: str,
        video_path: Path,
        title: str,
        description: str,
        publish_at: datetime,
        hashtags: Optional[list[str]] = None,
        thumb_path: Optional[Path] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        ch = get_channels("all")[lang_code]
        page_id = os.getenv(ch["fb_page_id_env"], "").strip()
        page_token = os.getenv(ch["fb_token_env"], "").strip()
        if not page_id or not page_token:
            print(f"[Facebook:{lang_code}] Missing Page ID or Token; skipping Facebook upload.")
            return None, None

        spec = FORMAT_SPECS[mode]
        merged_tags = hashtags or ch.get("default_hashtags", [])
        fb_title, fb_caption = self._format_facebook_caption(title, description, merged_tags, max_len=2000)
        should_schedule, sched_ts = self._resolve_fb_schedule(publish_at)
        file_size = video_path.stat().st_size

        if spec.is_short:
            # Facebook Reels API
            start_resp = requests.post(
                f"{GRAPH_BASE}/{page_id}/video_reels",
                data={"upload_phase": "start", "access_token": page_token},
                timeout=30,
            )
            start_resp.raise_for_status()
            start_data = start_resp.json()
            video_id = start_data["video_id"]
            upload_url = start_data["upload_url"]

            with open(video_path, "rb") as vf:
                up_resp = requests.post(
                    upload_url,
                    headers={
                        "Authorization": f"OAuth {page_token}",
                        "offset": "0",
                        "file_size": str(file_size),
                    },
                    data=vf,
                    timeout=300,
                )
                up_resp.raise_for_status()

            finish_payload = {
                "upload_phase": "finish",
                "video_id": video_id,
                "access_token": page_token,
                "description": fb_caption[:2000],
            }
            if should_schedule:
                finish_payload["video_state"] = "SCHEDULED"
                finish_payload["scheduled_publish_time"] = str(sched_ts)
            else:
                finish_payload["video_state"] = "PUBLISHED"

            fin_resp = requests.post(f"{GRAPH_BASE}/{page_id}/video_reels", data=finish_payload, timeout=60)
            fin_resp.raise_for_status()
            url = f"https://www.facebook.com/reel/{video_id}"
            print(f"[Facebook:{lang_code}] Reel scheduled: {url}")
            return video_id, url

        # Long / Medium: Resumable Video Upload
        start_resp = requests.post(
            f"{GRAPH_BASE}/{page_id}/videos",
            data={
                "upload_phase": "start",
                "file_size": str(file_size),
                "access_token": page_token,
            },
            timeout=30,
        )
        start_resp.raise_for_status()
        sdata = start_resp.json()
        session_id = sdata["upload_session_id"]
        video_id = sdata["video_id"]
        start_offset = int(sdata.get("start_offset", 0))
        end_offset = int(sdata.get("end_offset", file_size))

        with open(video_path, "rb") as vf:
            while start_offset < file_size:
                vf.seek(start_offset)
                chunk = vf.read(max(1, end_offset - start_offset))
                tr_resp = requests.post(
                    f"{GRAPH_BASE}/{page_id}/videos",
                    data={
                        "upload_phase": "transfer",
                        "upload_session_id": session_id,
                        "start_offset": str(start_offset),
                        "access_token": page_token,
                    },
                    files={"video_file_chunk": ("chunk.mp4", chunk, "application/octet-stream")},
                    timeout=300,
                )
                tr_resp.raise_for_status()
                tdata = tr_resp.json()
                next_start = int(tdata.get("start_offset", file_size))
                next_end = int(tdata.get("end_offset", file_size))
                if next_start == start_offset:
                    break
                start_offset, end_offset = next_start, next_end

        fin_payload = {
            "upload_phase": "finish",
            "upload_session_id": session_id,
            "access_token": page_token,
            "title": fb_title[:250],
            "description": fb_caption[:4500],
            "published": "false",
            "scheduled_publish_time": str(sched_ts),
        }
        fin_resp = requests.post(f"{GRAPH_BASE}/{page_id}/videos", data=fin_payload, timeout=60)
        fin_resp.raise_for_status()
        if thumb_path and thumb_path.exists():
            try:
                with open(thumb_path, "rb") as tf:
                    t_resp = requests.post(
                        f"{GRAPH_BASE}/{video_id}/thumbnails",
                        files={"source": ("thumb.jpg", tf, "image/jpeg")},
                        data={"is_preferred": "true", "access_token": page_token},
                        timeout=45,
                    )
                if t_resp.status_code != 200:
                    print(f"[Facebook:{lang_code}] Thumbnail upload warning: {t_resp.status_code} {t_resp.text[:120]}")
            except Exception as exc:
                print(f"[Facebook:{lang_code}] Thumbnail upload warning: {exc}")
        url = f"https://www.facebook.com/{page_id}/videos/{video_id}"
        print(f"[Facebook:{lang_code}] Long video scheduled: {url}")
        return video_id, url

    # ------------------------------------------------------------------
    # Telegram Notification
    # ------------------------------------------------------------------
    def send_telegram_summary(
        self,
        run_id: str,
        mode: str,
        topic_title: str,
        results: Dict[str, dict],
        slot_name: str = "",
        master_title: str = "",
        avg_duration_sec: float = 0.0,
    ) -> None:
        if not self.tg_token or not self.tg_chat_id:
            return
        resolved_slot = self.resolve_slot_name(mode, slot_name)
        batch_labels = {
            "short_1": "Short #1",
            "long": "Deep-Dive" if mode == "deep_dive" else "Medium",
            "short_2": "Short #2",
        }
        batch_name = batch_labels.get(resolved_slot, mode)
        if avg_duration_sec >= 60:
            dur_display = f"{int(round(avg_duration_sec // 60))}m"
        elif avg_duration_sec > 0:
            dur_display = f"{avg_duration_sec:.0f}s"
        else:
            dur_display = mode

        ok_count = sum(1 for info in results.values() if info.get("youtube_url") or info.get("facebook_url"))
        total_count = len(results)
        bst_tz = ZoneInfo("Asia/Dhaka")
        now_bst = datetime.now(bst_tz)

        lines = [
            f"🎬 <b>{html.escape(BRAND_NAME)} — {html.escape(batch_name)} ({dur_display}) | {ok_count}/{total_count} OK</b>",
            f"📌 {html.escape(topic_title)}",
            "",
        ]
        ordered_langs = [l for l in LANG_DISPLAY_ORDER if l in results] + [l for l in results if l not in LANG_DISPLAY_ORDER]
        for lang in ordered_langs:
            info = results[lang]
            if info.get("fatal_error"):
                lines.append(f"❌ {lang.upper()} — Failed: {html.escape(info['fatal_error'])}")
                continue

            yt_url = info.get("youtube_url")
            fb_url = info.get("facebook_url")
            yt_link = f'<a href="{html.escape(yt_url)}">YT</a>' if yt_url else ("YT ❌" if info.get("youtube_error") else "YT —")
            fb_link = f'<a href="{html.escape(fb_url)}">FB</a>' if fb_url else ("FB ❌" if info.get("facebook_error") else "FB —")

            pub_utc: Optional[datetime] = info.get("publish_at")
            if pub_utc:
                pub_bst = pub_utc.astimezone(bst_tz)
                if pub_bst.date() == now_bst.date():
                    day_lbl = "আজ"
                elif pub_bst.date() == (now_bst + timedelta(days=1)).date():
                    day_lbl = "কাল"
                else:
                    day_lbl = pub_bst.strftime("%d %b")
                time_label = f"{day_lbl} {pub_bst.strftime('%I:%M %p').lstrip('0')}"
            else:
                time_label = "—"

            lines.append(f"🌐 {lang.upper()} — {time_label} | {yt_link} • {fb_link}")

        try:
            r = requests.post(
                f"https://api.telegram.org/bot{self.tg_token}/sendMessage",
                json={
                    "chat_id": self.tg_chat_id,
                    "text": "\n".join(lines)[:4000],
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=20,
            )
            if r.status_code != 200:
                print(f"[Telegram] Summary HTTP {r.status_code}: {r.text}")
        except Exception as exc:
            print(f"[Telegram] Summary send warning: {exc}")

    def send_telegram_error(self, mode: str, error_msg: str) -> None:
        if not self.tg_token or not self.tg_chat_id:
            return
        text = (
            f"🚨 <b>{html.escape(BRAND_NAME)} — {html.escape(mode)} Run Failed</b>\n"
            f"<code>{html.escape(error_msg[:500])}</code>"
        )
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.tg_token}/sendMessage",
                json={"chat_id": self.tg_chat_id, "text": text, "parse_mode": "HTML"},
                timeout=15,
            )
        except Exception as exc:
            print(f"[Telegram] Error alert warning: {exc}")
