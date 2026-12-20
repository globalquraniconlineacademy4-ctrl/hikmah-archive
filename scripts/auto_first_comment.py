"""Duplicate-free 7-language Auto First Comment poster with 48h catch-up, >48h auto-cleanup, and unique AI comments."""

from __future__ import annotations

import os
import random
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List

import requests
from google import genai
from google.genai import types
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from engine.config import get_channels
from engine.db import DatabaseManager


FALLBACK_VARIATIONS = {
    "en": [
        "What struck you most about \"{title}\"? Share your reflection below and subscribe to Hikmah Archive.",
        "Which historical detail from \"{title}\" surprised you? Let us know in the comments!",
        "History preserves timeless lessons—what takeaway from \"{title}\" stays with you today?",
        "Have you explored this chapter of Islamic heritage before? Share your thoughts on \"{title}\" below.",
    ],
    "es": [
        "¿Qué te llamó más la atención de \"{title}\"? Comparte tu reflexión abajo y suscríbete a Hikmah Archive Español.",
        "¿Qué detalle histórico de \"{title}\" te sorprendió más? Cuéntanos en los comentarios.",
        "La historia guarda lecciones eternas: ¿qué enseñanza te deja \"{title}\"?",
        "¿Conocías este capítulo de nuestra historia? Deja tu opinión sobre \"{title}\" abajo.",
    ],
    "pt": [
        "O que mais chamou sua atenção em \"{title}\"? Compartilhe sua reflexão abaixo e inscreva-se no Hikmah Archive Português.",
        "Qual detalhe histórico de \"{title}\" mais surpreendeu você? Comente abaixo!",
        "A história guarda lições eternas — qual aprendizado você leva de \"{title}\"?",
        "Você já conhecia esse capítulo? Deixe sua opinião sobre \"{title}\" nos comentários.",
    ],
    "fr": [
        "Qu'est-ce qui vous a le plus marqué dans \"{title}\" ? Partagez votre réflexion et abonnez-vous à Hikmah Archive Français.",
        "Quel détail historique de \"{title}\" vous a le plus surpris ? Dites-le-nous en commentaire.",
        "L'histoire renferme une sagesse intemporelle : quelle leçon retenez-vous de \"{title}\" ?",
        "Connaissiez-vous ce chapitre ? Partagez votre avis sur \"{title}\" ci-dessous.",
    ],
    "de": [
        "Was hat dich an \"{title}\" am meisten beeindruckt? Teile deine Gedanken unten und abonniere Hikmah Archive Deutsch.",
        "Welches historische Detail aus \"{title}\" hat dich am meisten überrascht? Schreib es in die Kommentare!",
        "Geschichte bewahrt zeitlose Weisheit – welche Lehre nimmst du aus \"{title}\" mit?",
        "Kanntest du dieses Kapitel bereits? Teile deine Sicht zu \"{title}\" unten.",
    ],
    "ja": [
        "「{title}」で最も心に響いた点はどこですか？ぜひコメント欄でご感想をお聞かせください。",
        "「{title}」の歴史の中で特に印象に残った発見は何でしたか？ぜひ教えてください。",
        "歴史には時代を超えた知恵があります。「{title}」からどんな学びを得ましたか？",
        "この歴史的なテーマについてどう思われますか？「{title}」へのご感想をコメントでお待ちしています。",
    ],
    "ko": [
        "\"{title}\"에서 가장 인상 깊었던 부분은 무엇인가요? 댓글로 생각을 나누어 주세요.",
        "\"{title}\"의 역사적 이야기 중 가장 놀라웠던 사실은 무엇이었나요? 아래에 남겨주세요!",
        "역사 속에는 시대를 초월한 지혜가 담겨 있습니다. \"{title}\"에서 어떤 교훈을 얻으셨나요?",
        "이 역사적 주제에 대해 어떻게 생각하시나요? \"{title}\"에 대한 의견을 댓글로 공유해 주세요.",
    ],
}


def _generate_unique_comment(lang_code: str, title: str, topic_key: str, recent_list: List[str]) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    ch = get_channels("all")[lang_code]
    recent_block = "\n".join(f"- {r}" for r in recent_list[-6:]) or "- (none)"

    if api_key:
        prompt = (
            f"Write ONE unique, dignified, thought-provoking first comment in {ch['language_name']} "
            f"specifically about the '{ch['channel_name']}' video titled '{title}' (topic: {topic_key}).\n"
            f"DO NOT repeat or closely mimic any of these recent comments:\n{recent_block}\n\n"
            "Rules:\n"
            "1. Reference the specific subject of the title naturally.\n"
            "2. 1-2 short sentences with a reflective question inviting thoughtful discussion.\n"
            "3. Strictly scholarly & halal tone, max 1 subtle emoji.\n"
            "Return ONLY the comment text."
        )
        try:
            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.75),
            )
            text = re.sub(r"\s+", " ", (resp.text or "")).strip().strip('"')
            if text and text not in recent_list:
                return text[:450]
        except Exception as exc:
            print(f"[FirstComment:{lang_code}] Gemini fallback: {exc}")

    pool = FALLBACK_VARIATIONS.get(lang_code, FALLBACK_VARIATIONS["en"])
    short_title = title[:60].strip()
    candidates = [tpl.format(title=short_title) for tpl in pool]
    fresh = [c for c in candidates if c not in recent_list]
    return random.choice(fresh or candidates)


def _get_yt_service(ch: dict):
    cid = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    csec = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    rt = os.getenv(ch["youtube_token_env"], "").strip()
    if not (cid and csec and rt):
        return None
    creds = Credentials(
        None,
        refresh_token=rt,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=cid,
        client_secret=csec,
    )
    creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _post_youtube_comment(lang_code: str, yt, video_id: str, comment_text: str) -> bool:
    if not (yt and video_id):
        return False
    try:
        existing = yt.commentThreads().list(part="snippet", videoId=video_id, maxResults=5).execute()
        if existing.get("items"):
            ch_res = yt.channels().list(part="id", mine=True).execute()
            my_cid = (ch_res.get("items") or [{}])[0].get("id")
            for item in existing["items"]:
                author_cid = item["snippet"]["topLevelComment"]["snippet"].get("authorChannelId", {}).get("value")
                if my_cid and author_cid == my_cid:
                    print(f"[FirstComment:YT:{lang_code}] Already commented on {video_id}; marking synced.")
                    return True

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


def _parse_dt(iso_ts: str) -> datetime | None:
    if not iso_ts:
        return None
    try:
        return datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    except Exception:
        return None


def main() -> None:
    db = DatabaseManager()
    local = db._read_local()
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    cutoff_48h = now - timedelta(hours=48)
    # Keep commented records for 72h (> 48h scan window) so expired items clean up safely without duplicates
    cleanup_cutoff = now - timedelta(hours=72)

    # Migrate legacy list format to timestamped dict {key: iso_ts}
    raw_fc = local.get("first_commented_records")
    if isinstance(raw_fc, dict):
        commented_map: Dict[str, str] = dict(raw_fc)
    else:
        commented_map = {str(k): now_iso for k in local.get("first_commented", [])}

    recent_comments_by_lang: Dict[str, List[str]] = local.get("recent_first_comments", {})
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

    channels = get_channels("all")
    yt_services: Dict[str, object] = {}
    comment_cache: Dict[tuple, str] = {}
    new_comments = 0

    def _get_yt(lang_code: str):
        if lang_code not in yt_services:
            yt_services[lang_code] = _get_yt_service(channels[lang_code])
        return yt_services[lang_code]

    # 1. Process DB-tracked videos (all 7 languages, 48h window)
    for v in videos[-100:]:
        lang = v.get("language_code", "en")
        if lang not in channels:
            continue
        ch = channels[lang]
        title = v.get("title", "Hikmah Archive")
        topic_key = v.get("topic_key", "history")

        yt_id = v.get("youtube_video_id")
        yt_dt = _parse_dt(v.get("youtube_publish_at") or "")
        fb_id = v.get("facebook_video_id")
        fb_dt = _parse_dt(v.get("facebook_publish_at") or "")

        yt_key = f"yt:{yt_id}" if yt_id else ""
        fb_key = f"fb:{fb_id}" if fb_id else ""

        need_yt = bool(yt_id and yt_key not in commented_map and yt_dt and cutoff_48h <= yt_dt <= now)
        need_fb = bool(fb_id and fb_key not in commented_map and fb_dt and cutoff_48h <= fb_dt <= now)
        if not (need_yt or need_fb):
            continue

        c_key = (lang, topic_key)
        if c_key not in comment_cache:
            recent_list = recent_comments_by_lang.get(lang, [])
            txt = _generate_unique_comment(lang, title, topic_key, recent_list)
            comment_cache[c_key] = txt
            recent_comments_by_lang.setdefault(lang, []).append(txt)
            recent_comments_by_lang[lang] = recent_comments_by_lang[lang][-10:]
        text = comment_cache[c_key]

        if need_yt and _post_youtube_comment(lang, _get_yt(lang), yt_id, text):
            commented_map[yt_key] = now_iso
            new_comments += 1
        if need_fb and _post_facebook_comment(lang, ch, fb_id, text):
            commented_map[fb_key] = now_iso
            new_comments += 1

    # 2. Live 48-hour catch-up scan across all 7 YouTube & 7 Facebook channels
    for lang, ch in channels.items():
        try:
            yt = _get_yt(lang)
            if yt:
                ch_info = yt.channels().list(part="contentDetails", mine=True).execute()
                uploads_id = (ch_info.get("items") or [{}])[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
                if uploads_id:
                    pl = yt.playlistItems().list(part="contentDetails", maxResults=4, playlistId=uploads_id).execute()
                    vids = [x["contentDetails"]["videoId"] for x in pl.get("items", []) if x.get("contentDetails", {}).get("videoId")]
                    if vids:
                        v_res = yt.videos().list(part="snippet,status", id=",".join(vids)).execute()
                        for item in v_res.get("items", []):
                            vid = item["id"]
                            if f"yt:{vid}" in commented_map:
                                continue
                            if item.get("status", {}).get("privacyStatus") != "public":
                                continue
                            pub_dt = _parse_dt(item.get("snippet", {}).get("publishedAt", ""))
                            if pub_dt and pub_dt >= cutoff_48h:
                                recent_list = recent_comments_by_lang.get(lang, [])
                                txt = _generate_unique_comment(lang, item["snippet"].get("title", "Hikmah Archive"), "islamic-history", recent_list)
                                if _post_youtube_comment(lang, yt, vid, txt):
                                    commented_map[f"yt:{vid}"] = now_iso
                                    recent_comments_by_lang.setdefault(lang, []).append(txt)
                                    recent_comments_by_lang[lang] = recent_comments_by_lang[lang][-10:]
                                    new_comments += 1
        except Exception as exc:
            print(f"[FirstComment:Catchup:YT:{lang}] Warning: {exc}")

        try:
            page_id = os.getenv(ch["fb_page_id_env"], "").strip()
            fb_tok = os.getenv(ch["fb_token_env"], "").strip()
            if page_id and fb_tok:
                r = requests.get(
                    f"https://graph.facebook.com/v21.0/{page_id}/videos",
                    params={"fields": "id,title,created_time,published", "limit": 4, "access_token": fb_tok},
                    timeout=15,
                )
                if r.status_code == 200:
                    for item in r.json().get("data", []):
                        fid = item.get("id")
                        if not fid or f"fb:{fid}" in commented_map:
                            continue
                        if not item.get("published", True):
                            continue
                        cdt = _parse_dt(item.get("created_time", ""))
                        if cdt and cdt >= cutoff_48h:
                            recent_list = recent_comments_by_lang.get(lang, [])
                            txt = _generate_unique_comment(lang, item.get("title") or "Hikmah Archive", "islamic-history", recent_list)
                            if _post_facebook_comment(lang, ch, fid, txt):
                                commented_map[f"fb:{fid}"] = now_iso
                                recent_comments_by_lang.setdefault(lang, []).append(txt)
                                recent_comments_by_lang[lang] = recent_comments_by_lang[lang][-10:]
                                new_comments += 1
        except Exception as exc:
            print(f"[FirstComment:Catchup:FB:{lang}] Warning: {exc}")

    # 3. Auto-cleanup: remove commented IDs older than 72h (> 48h scan window) & compact logs
    pruned_map = {
        k: ts for k, ts in commented_map.items()
        if (_parse_dt(ts) or now) >= cleanup_cutoff
    }
    removed_count = len(commented_map) - len(pruned_map)
    local["first_commented_records"] = pruned_map
    local.pop("first_commented", None)
    local["recent_first_comments"] = recent_comments_by_lang
    if len(local.get("activity_logs", [])) > 100:
        local["activity_logs"] = local["activity_logs"][-100:]
    db._write_local(local)
    print(f"[FirstComment] Completed. New comments: {new_comments} | Cleaned (>72h) records: {removed_count}")


if __name__ == "__main__":
    main()
