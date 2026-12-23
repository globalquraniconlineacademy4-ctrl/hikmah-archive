"""Duplicate-free 7-language Auto First Comment poster with pending queue cleanup, API dup-check, and 48h catch-up."""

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

from engine.config import ENABLE_YOUTUBE_AUTO_COMMENT, get_channels
from engine.db import DatabaseManager


FALLBACK_VARIATIONS = {
    "en": [
        "Wait—did you already know this about \"{title}\", or was that a surprise? Drop your thoughts below!",
        "Which part of \"{title}\" stood out most to you? Curious to hear everyone's perspective.",
        "Honestly, \"{title}\" makes you look at history differently—what's your biggest takeaway?",
        "Have you ever read about \"{title}\" before? Let's discuss in the comments!",
    ],
    "es": [
        "¿Ya conocías esta historia sobre \"{title}\" o te sorprendió? Cuéntanos en los comentarios.",
        "¿Qué parte de \"{title}\" te pareció más fascinante? Queremos leer tu opinión.",
        "La verdad, \"{title}\" te hace ver la historia con otros ojos... ¿qué opinas tú?",
        "¿Habías escuchado antes sobre \"{title}\"? ¡Te leemos abajo!",
    ],
    "pt": [
        "Você já conhecia essa história sobre \"{title}\" ou foi novidade? Conta aqui nos comentários!",
        "Qual detalhe de \"{title}\" mais chamou sua atenção? Quero saber a sua opinião.",
        "Sinceramente, \"{title}\" muda a forma como vemos o passado — o que você achou?",
        "Já tinha ouvido falar sobre \"{title}\" antes? Vamos conversar nos comentários!",
    ],
    "fr": [
        "Connaissiez-vous déjà cette histoire sur \"{title}\" ou est-ce une découverte ? Dites-le en commentaire !",
        "Quel moment de \"{title}\" vous a le plus marqué ? Curieux de lire vos avis.",
        "Franchement, \"{title}\" fait réfléchir sur notre héritage... qu'en pensez-vous ?",
        "Aviez-vous déjà entendu parler de \"{title}\" ? Partagez votre point de vue ci-dessous !",
    ],
    "de": [
        "Wusstest du das schon über \"{title}\", oder hat es dich überrascht? Schreib's in die Kommentare!",
        "Welcher Teil von \"{title}\" hat dich am meisten fasziniert? Bin gespannt auf eure Gedanken.",
        "Ehrlich gesagt lässt einen \"{title}\" ganz neu über Geschichte nachdenken – was meinst du?",
        "Hattest du vorher schon von \"{title}\" gehört? Lass uns unten diskutieren!",
    ],
    "ja": [
        "「{title}」について、以前からご存知でしたか？一番印象に残ったポイントをぜひ教えてください！",
        "「{title}」の中で特に驚いたのはどの部分でしたか？コメントで感想を聞かせてください。",
        "「{title}」を知ると歴史の見方が変わりますよね。皆さんはどう感じましたか？",
        "「{title}」のような歴史の知恵、もっと知りたい方はぜひ感想を残してくださいね！",
    ],
    "ko": [
        "\"{title}\"에 대해 원래 알고 계셨나요, 아니면 새롭게 알게 되셨나요? 댓글로 의견 남겨주세요!",
        "\"{title}\" 이야기 중 가장 놀라웠던 부분은 무엇인가요? 여러분의 생각이 궁금합니다.",
        "솔직히 \"{title}\"를 보면 역사가 새롭게 보이네요. 오늘 가장 크게 와닿은 점은 무엇인가요?",
        "\"{title}\"에 대해 들어보신 적 있나요? 아래 댓글에서 함께 이야기 나눠요!",
    ],
}


def _generate_unique_comment(lang_code: str, title: str, topic_key: str, recent_list: List[str]) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    ch = get_channels("all")[lang_code]
    recent_block = "\n".join(f"- {r}" for r in recent_list[-6:]) or "- (none)"

    if api_key:
        prompt = (
            f"Write ONE natural, conversational, engaging first comment in everyday spoken {ch['language_name']} "
            f"from the creator of '{ch['channel_name']}' for the video titled '{title}' (topic: {topic_key}).\n"
            f"DO NOT repeat or closely mimic these recent comments:\n{recent_block}\n\n"
            "Rules:\n"
            "1. Sound like a real thoughtful human host talking to their local audience—NOT robotic, NOT generic spam.\n"
            "2. Reference a specific angle of the title and ask ONE natural, curiosity-sparking question.\n"
            "3. 1-2 short sentences, dignified & halal tone, max 1 subtle emoji.\n"
            "Return ONLY the comment text."
        )
        try:
            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.8),
            )
            text = re.sub(r"https?://\S+", "", (resp.text or ""))
            text = re.sub(r"\s+", " ", text).strip().strip('"')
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
        existing = yt.commentThreads().list(part="snippet", videoId=video_id, maxResults=10).execute()
        if existing.get("items"):
            ch_res = yt.channels().list(part="id", mine=True).execute()
            my_cid = (ch_res.get("items") or [{}])[0].get("id")
            for item in existing["items"]:
                author_cid = item["snippet"]["topLevelComment"]["snippet"].get("authorChannelId", {}).get("value")
                if my_cid and author_cid == my_cid:
                    print(f"[FirstComment:YT:{lang_code}] Already commented on {video_id}; skipping.")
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
    page_id = os.getenv(ch["fb_page_id_env"], "").strip()
    tok = os.getenv(ch["fb_token_env"], "").strip()
    if not (tok and video_id):
        return False
    try:
        # API duplicate check on Facebook before posting
        chk = requests.get(
            f"https://graph.facebook.com/v21.0/{video_id}/comments",
            params={"fields": "from", "limit": 10, "access_token": tok},
            timeout=15,
        )
        if chk.status_code == 200:
            for c in chk.json().get("data", []):
                if str((c.get("from") or {}).get("id", "")) == page_id:
                    print(f"[FirstComment:FB:{lang_code}] Already commented on {video_id}; skipping.")
                    return True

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
    cleanup_cutoff = now - timedelta(hours=72)

    raw_fc = local.get("first_commented_records")
    commented_map: Dict[str, str] = dict(raw_fc) if isinstance(raw_fc, dict) else {}
    recent_comments_by_lang: Dict[str, List[str]] = local.get("recent_first_comments", {})
    pending_queue: List[Dict] = list(local.get("pending_first_comments", []))

    channels = get_channels("all")
    yt_services: Dict[str, object] = {}
    comment_cache: Dict[tuple, str] = {}
    new_comments = 0

    def _get_yt(lang_code: str):
        if lang_code not in yt_services:
            yt_services[lang_code] = _get_yt_service(channels[lang_code])
        return yt_services[lang_code]

    # 1. Process pending_first_comments queue & immediately remove completed entries
    remaining_pending: List[Dict] = []
    for item in pending_queue:
        lang = item.get("language_code", "en")
        if lang not in channels:
            continue
        ch = channels[lang]
        title = item.get("title", "Hikmah Archive")
        topic_key = item.get("topic_key", "history")

        yt_id = item.get("youtube_video_id")
        yt_dt = _parse_dt(item.get("youtube_publish_at") or "")
        fb_id = item.get("facebook_video_id")
        fb_dt = _parse_dt(item.get("facebook_publish_at") or "")

        yt_key = f"yt:{yt_id}" if yt_id else ""
        fb_key = f"fb:{fb_id}" if fb_id else ""

        yt_done = (not ENABLE_YOUTUBE_AUTO_COMMENT) or (not yt_id) or (yt_key in commented_map)
        fb_done = (not fb_id) or (fb_key in commented_map)

        need_yt = bool(ENABLE_YOUTUBE_AUTO_COMMENT and yt_id and not yt_done and yt_dt and yt_dt <= now)
        need_fb = bool(fb_id and not fb_done and fb_dt and fb_dt <= now)

        if need_yt or need_fb:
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
                yt_done = True
                new_comments += 1
            if need_fb and _post_facebook_comment(lang, ch, fb_id, text):
                commented_map[fb_key] = now_iso
                fb_done = True
                new_comments += 1

        # Keep in queue ONLY if still pending and within 72h
        is_expired = (yt_dt and yt_dt < cleanup_cutoff) and (fb_dt and fb_dt < cleanup_cutoff)
        if not (yt_done and fb_done) and not is_expired:
            remaining_pending.append(item)

    # 2. 48-hour live catch-up scan across channels (catches manual/untracked videos)
    for lang, ch in channels.items():
        if ENABLE_YOUTUBE_AUTO_COMMENT:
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

    # 3. Prune commented_map (>72h) & save cleaned pending queue
    pruned_map = {k: ts for k, ts in commented_map.items() if (_parse_dt(ts) or now) >= cleanup_cutoff}
    removed_records = len(commented_map) - len(pruned_map)
    local["pending_first_comments"] = remaining_pending
    local["first_commented_records"] = pruned_map
    local["recent_first_comments"] = recent_comments_by_lang
    if len(local.get("activity_logs", [])) > 100:
        local["activity_logs"] = local["activity_logs"][-100:]
    db._write_local(local)
    print(
        f"[FirstComment] Done. New comments: {new_comments} | "
        f"Pending queue remaining: {len(remaining_pending)} | Cleaned (>72h): {removed_records}"
    )


if __name__ == "__main__":
    main()
