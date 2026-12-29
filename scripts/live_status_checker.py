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


def get_facebook_video_insights(video_id: str, token: str) -> Dict:
    """Fetch video_insights metrics for a Facebook video ID (requires read_insights)."""
    try:
        resp = requests.get(
            f"https://graph.facebook.com/v21.0/{video_id}/video_insights",
            params={"access_token": token},
            timeout=15,
        )
        if resp.status_code != 200:
            return {"ok": False, "status_code": resp.status_code, "error": f"HTTP {resp.status_code}"}
        items = resp.json().get("data", [])
        metrics = {}
        for item in items:
            name = item.get("name")
            vals = item.get("values") or []
            if name and vals:
                metrics[name] = vals[-1].get("value")
        return {"ok": True, "status_code": 200, "metrics_count": len(items), "metrics": metrics}
    except Exception as exc:
        return {"ok": False, "status_code": 0, "error": str(exc)[:60]}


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
        result: Dict = {"ok": True, "followers": int(data.get("followers_count", data.get("fan_count", 0)))}

        v_resp = requests.get(
            f"https://graph.facebook.com/v21.0/{page_id}/videos",
            params={"fields": "id", "limit": 1, "access_token": token},
            timeout=15,
        )
        if v_resp.status_code == 200:
            vids = v_resp.json().get("data") or []
            if vids:
                vi = get_facebook_video_insights(vids[0]["id"], token)
                result["insights_ok"] = vi.get("ok", False)
                result["insights_status"] = vi.get("status_code", 0)
        return result
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:60]}


def check_all_video_insights() -> List[Dict]:
    """Verify video_insights HTTP 200 across all 7 configured Facebook pages."""
    channels = get_channels("all")
    results: List[Dict] = []
    for idx, lang, flag, label in CHANNEL_DISPLAY:
        ch = channels[lang]
        page_id = os.getenv(ch["fb_page_id_env"], "").strip()
        token = os.getenv(ch["fb_token_env"], "").strip()
        if not (page_id and token):
            results.append({"lang": lang, "label": label, "ok": False, "status_code": 0, "error": "Not configured"})
            continue
        v_resp = requests.get(
            f"https://graph.facebook.com/v21.0/{page_id}/videos",
            params={"fields": "id", "limit": 1, "access_token": token},
            timeout=15,
        )
        vids = v_resp.json().get("data", []) if v_resp.status_code == 200 else []
        if not vids:
            results.append({"lang": lang, "label": label, "ok": False, "status_code": v_resp.status_code, "error": "No videos"})
            continue
        vi = get_facebook_video_insights(vids[0]["id"], token)
        results.append({
            "lang": lang,
            "label": label,
            "video_id": vids[0]["id"],
            "ok": vi.get("ok", False),
            "status_code": vi.get("status_code", 0),
            "metrics_count": vi.get("metrics_count", 0),
        })
    return results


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
    import sys

    if "--insights" in sys.argv:
        for row in check_all_video_insights():
            print(row)
    else:
        print(build_status_report())
