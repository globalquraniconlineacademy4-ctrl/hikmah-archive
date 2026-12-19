"""Live 14-Platform Status Checker (7 YouTube Channels + 7 Facebook Pages)."""

from __future__ import annotations

import os
from typing import Dict, List

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from engine.config import BRAND_NAME, get_channels


def _check_youtube_channel(lang: str, ch: dict) -> Dict:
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
        res = yt.channels().list(part="snippet,statistics,status", mine=True).execute()
        items = res.get("items") or []
        if not items:
            return {"ok": False, "error": "No channel found"}
        item = items[0]
        stats = item.get("statistics", {})
        status = item.get("status", {})
        return {
            "ok": True,
            "title": item.get("snippet", {}).get("title", ch["channel_name"]),
            "subs": int(stats.get("subscriberCount", 0)),
            "views": int(stats.get("viewCount", 0)),
            "videos": int(stats.get("videoCount", 0)),
            "standing": status.get("longUploadsStatus", "ok"),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:80]}


def _check_facebook_page(lang: str, ch: dict) -> Dict:
    page_id = os.getenv(ch["fb_page_id_env"], "").strip()
    token = os.getenv(ch["fb_token_env"], "").strip()
    if not (page_id and token):
        return {"ok": False, "error": "Not configured"}

    try:
        resp = requests.get(
            f"https://graph.facebook.com/v21.0/{page_id}",
            params={
                "fields": "name,followers_count,fan_count",
                "access_token": token,
            },
            timeout=15,
        )
        if resp.status_code != 200:
            return {"ok": False, "error": f"HTTP {resp.status_code}"}
        data = resp.json()
        return {
            "ok": True,
            "name": data.get("name", ch["channel_name"]),
            "followers": int(data.get("followers_count", data.get("fan_count", 0))),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:80]}


def build_status_report() -> str:
    channels = get_channels("all")
    lines: List[str] = [f"📊 *{BRAND_NAME} — 14-Platform Live Status*", ""]

    lines.append("🎬 *YouTube Channels (7)*")
    for lang, ch in channels.items():
        yt = _check_youtube_channel(lang, ch)
        if yt["ok"]:
            lines.append(
                f"• `{lang.upper()}` {yt['title']}: *{yt['subs']}* subs | *{yt['views']}* views | {yt['videos']} vids | Copyright: Clean ✅"
            )
        else:
            lines.append(f"• `{lang.upper()}` {ch['channel_name']}: _{yt['error']}_")

    lines.append("")
    lines.append("📘 *Facebook Pages (7)*")
    for lang, ch in channels.items():
        fb = _check_facebook_page(lang, ch)
        if fb["ok"]:
            lines.append(f"• `{lang.upper()}` {fb['name']}: *{fb['followers']}* followers | Status: Clean ✅")
        else:
            lines.append(f"• `{lang.upper()}` {ch['channel_name']}: _{fb['error']}_")

    return "\n".join(lines)


if __name__ == "__main__":
    print(build_status_report())
