"""Duplicate-free 7-language Auto First Comment poster for YouTube & Facebook."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Dict, List, Set

import requests
from google import genai
from google.genai import types
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from engine.config import BASE_DIR, LOCAL_DB_PATH, get_channels
from engine.db import DatabaseManager


FALLBACK_COMMENTS = {
    "en": "What lesson from this history stood out to you the most? Share your reflection below and subscribe to Hikmah Archive for authentic history & timeless wisdom.",
    "es": "¿Qué enseñanza de esta historia te impactó más? Comparte tu reflexión abajo y suscríbete a Hikmah Archive Español para más historia y sabiduría.",
    "pt": "Qual lição desta história mais marcou você? Deixe sua reflexão nos comentários e inscreva-se no Hikmah Archive Português.",
    "fr": "Quelle leçon de cette histoire vous a le plus marqué ? Partagez votre réflexion ci-dessous et abonnez-vous à Hikmah Archive Français.",
    "de": "Welche Erkenntnis aus dieser Geschichte hat dich am meisten beeindruckt? Teile deine Gedanken unten und abonniere Hikmah Archive Deutsch.",
    "ja": "この歴史の中で最も心に響いた学びは何ですか？ぜひコメント欄でご感想を共有し、Hikmah Archive 日本語をチャンネル登録してください。",
    "ko": "이 역사에서 가장 깊이 와닿은 교훈은 무엇인가요? 댓글로 생각을 나누어 주시고 Hikmah Archive 한국어를 구독해 주세요.",
}


def _generate_first_comment(lang_code: str, title: str, topic_key: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    ch = get_channels("all")[lang_code]
    if not api_key:
        return FALLBACK_COMMENTS.get(lang_code, FALLBACK_COMMENTS["en"])

    prompt = (
        f"Write ONE dignified, thought-provoking, respectful first comment in {ch['language_name']} "
        f"for the '{ch['channel_name']}' video titled '{title}' (topic: {topic_key}).\n"
        "Rules: 1-2 short sentences, ask a reflective question about this historical/wisdom topic, "
        "invite viewers to share their thoughts, strictly scholarly & halal tone, no emojis spam (at most 1 subtle emoji). "
        "Return ONLY the comment text."
    )
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.6),
        )
        text = re.sub(r"\s+", " ", (resp.text or "")).strip().strip('"')
        if text:
            return text[:450]
    except Exception as exc:
        print(f"[FirstComment:{lang_code}] Gemini fallback: {exc}")
    return FALLBACK_COMMENTS.get(lang_code, FALLBACK_COMMENTS["en"])


def _post_youtube_comment(lang_code: str, ch: dict, video_id: str, comment_text: str) -> bool:
    cid = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    csec = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    rt = os.getenv(ch["youtube_token_env"], "").strip()
    if not (cid and csec and rt and video_id):
        return False
    try:
        creds = Credentials(
            None,
            refresh_token=rt,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=cid,
            client_secret=csec,
        )
        creds.refresh(Request())
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        yt.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {"snippet": {"textOriginal": comment_text}},
                }
            },
        ).execute()
        print(f"[FirstComment:YT:{lang_code}] Posted on {video_id}")
        return True
    except Exception as exc:
        print(f"[FirstComment:YT:{lang_code}] Warning on {video_id}: {exc}")
        return False


def _post_facebook_comment(lang_code: str, ch: dict, video_id: str, comment_text: str) -> bool:
    tok = os.getenv(ch["fb_token_env"], "").strip()
    if not (tok and video_id):
        return False
    try:
        r = requests.post(
            f"https://graph.facebook.com/v21.0/{video_id}/comments",
            data={"message": comment_text, "access_token": tok},
            timeout=25,
        )
        if r.status_code == 200:
            print(f"[FirstComment:FB:{lang_code}] Posted on {video_id}")
            return True
        print(f"[FirstComment:FB:{lang_code}] HTTP {r.status_code} on {video_id}: {r.text[:150]}")
    except Exception as exc:
        print(f"[FirstComment:FB:{lang_code}] Warning on {video_id}: {exc}")
    return False


def _is_due(iso_ts: str, now: datetime) -> bool:
    if not iso_ts:
        return False
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        return now >= dt
    except Exception:
        return False


def main() -> None:
    db = DatabaseManager()
    local = db._read_local()
    commented: Set[str] = set(local.get("first_commented", []))
    videos: List[Dict] = list(local.get("videos", []))

    if db.supabase is not None:
        try:
            res = db.supabase.table("videos").select("*").order("created_at", desc=True).limit(100).execute()
            seen_ids = {(v.get("youtube_video_id"), v.get("facebook_video_id")) for v in videos}
            for row in res.data or []:
                key = (row.get("youtube_video_id"), row.get("facebook_video_id"))
                if key not in seen_ids:
                    videos.append(row)
        except Exception as exc:
            print(f"[FirstComment] Supabase read fallback: {exc}")

    now = datetime.now(timezone.utc)
    channels = get_channels("all")
    comment_cache: Dict[tuple, str] = {}
    new_comments = 0

    for v in videos[-100:]:
        lang = v.get("language_code", "en")
        if lang not in channels:
            continue
        ch = channels[lang]
        title = v.get("title", "Hikmah Archive")
        topic_key = v.get("topic_key", "history")

        yt_id = v.get("youtube_video_id")
        yt_pub = v.get("youtube_publish_at") or ""
        fb_id = v.get("facebook_video_id")
        fb_pub = v.get("facebook_publish_at") or ""

        yt_key = f"yt:{yt_id}" if yt_id else ""
        fb_key = f"fb:{fb_id}" if fb_id else ""

        need_yt = bool(yt_id and yt_key not in commented and _is_due(yt_pub, now))
        need_fb = bool(fb_id and fb_key not in commented and _is_due(fb_pub, now))
        if not (need_yt or need_fb):
            continue

        c_key = (lang, topic_key)
        if c_key not in comment_cache:
            comment_cache[c_key] = _generate_first_comment(lang, title, topic_key)
        text = comment_cache[c_key]

        if need_yt and _post_youtube_comment(lang, ch, yt_id, text):
            commented.add(yt_key)
            new_comments += 1
        if need_fb and _post_facebook_comment(lang, ch, fb_id, text):
            commented.add(fb_key)
            new_comments += 1

    local["first_commented"] = sorted(commented)[-1000:]
    db._write_local(local)
    print(f"[FirstComment] Completed. New comments posted: {new_comments}")


if __name__ == "__main__":
    main()
