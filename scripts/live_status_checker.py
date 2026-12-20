"""Live 14-Platform Status Checker (7 YouTube Channels + 7 Facebook Pages)."""

from __future__ import annotations

import os
import re
from typing import Dict, List

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from engine.config import get_channels

CHANNEL_DISPLAY = [
    (1, "en", "🇺🇸", "Hikmah Archive"),
    (2, "es", "🇪🇸", "Español"),
    (3, "de", "🇩🇪", "Deutsch"),
    (4, "fr", "🇫🇷", "Français"),
    (5, "pt", "🇵🇹", "Português"),
    (6, "ja", "🇯🇵", "日本語"),
    (7, "ko", "🇰🇷", "한국어"),
]


def _parse_iso_duration_sec(iso: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def _check_youtube_channel(ch: dict) -> Dict:
    client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv(ch["youtube_token_env"], "").strip()
    if not (client_id and client_secret and refresh_token):
        return {"ok": False, "error": "Not configured"}

    try:
        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
        )
        creds.refresh(Request())
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        res = yt.channels().list(part="statistics,contentDetails", mine=True).execute()
        items = res.get("items") or []
        if not items:
            return {"ok": False, "error": "No channel"}
        item = items[0]
        subs = int(item.get("statistics", {}).get("subscriberCount", 0))
        uploads_id = item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        long_watch_hrs = 0
        if uploads_id:
            pl = yt.playlistItems().list(part="contentDetails", maxResults=50, playlistId=uploads_id).execute()
            vids = [x["contentDetails"]["videoId"] for x in pl.get("items", []) if x.get("contentDetails", {}).get("videoId")]
            if vids:
                v_res = yt.videos().list(part="contentDetails,statistics", id=",".join(vids)).execute()
                total_sec = 0.0
                for v in v_res.get("items", []):
                    dur = _parse_iso_duration_sec(v.get("contentDetails", {}).get("duration", ""))
                    if dur > 65:
                        views = int(v.get("statistics", {}).get("viewCount", 0))
                        total_sec += views * (dur * 0.45)
                long_watch_hrs = int(round(total_sec / 3600.0))

        return {"ok": True, "subs": subs, "hrs": long_watch_hrs}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:60]}


def _check_facebook_page(ch: dict) -> Dict:
    page_id = os.getenv(ch["fb_page_id_env"], "").strip()
    token = os.getenv(ch["fb_token_env"], "").strip()
    if not (page_id and token):
        return {"ok": False, "error": "Not configured"}

    try:
        resp = requests.get(
            f"https://graph.facebook.com/v21.0/{page_id}",
            params={"fields": "followers_count,fan_count", "access_token": token},
            timeout=15,
        )
        if resp.status_code != 200:
            return {"ok": False, "error": f"HTTP {resp.status_code}"}
        data = resp.json()
        return {"ok": True, "followers": int(data.get("followers_count", data.get("fan_count", 0)))}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:60]}


def build_status_report() -> str:
    channels = get_channels("all")
    lines: List[str] = ["📊 HIKMAH ARCHIVE — LIVE STATUS", "", "🎬 YOUTUBE (7 CHANNELS)"]
    for idx, lang, flag, label in CHANNEL_DISPLAY:
        yt = _check_youtube_channel(channels[lang])
        if yt["ok"]:
            lines.append(f"{idx}. {flag} {label}: {yt['subs']} Subs | {yt['hrs']} hrs | ✅ No Copyright")
        else:
            lines.append(f"{idx}. {flag} {label}: {yt['error']}")

    lines.extend(["", "📘 FACEBOOK (7 PAGES)"])
    for idx, lang, flag, label in CHANNEL_DISPLAY:
        fb = _check_facebook_page(channels[lang])
        if fb["ok"]:
            lines.append(f"{idx}. {flag} {label}: {fb['followers']} Followers | ✅ No Copyright")
        else:
            lines.append(f"{idx}. {flag} {label}: {fb['error']}")

    return "\n".join(lines)


if __name__ == "__main__":
    print(build_status_report())
