"""Send a concise plain-text Telegram summary for the weekly topic audit."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
WEIGHTS_PATH = BASE_DIR / "config" / "topic_weights.json"


def _strip_md(text: str) -> str:
    cleaned = re.sub(r"[`*_#|{}\[\]]+", "", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()


def _fmt_top(langs: list) -> str:
    picks = []
    for row in langs[:2]:
        lang = _strip_md(row.get("lang", "")).upper()
        views = int(row.get("total_views", 0) or 0)
        if lang:
            picks.append(f"{lang} ({views}v)")
    return ", ".join(picks) if picks else "none"


def _build_message(outcome: str) -> str:
    status_word = "OK" if outcome == "success" else "FAIL"
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    yt_elig = 0
    yt_views = 0
    yt_top = "none"
    fb_elig = 0
    fb_views = 0
    fb_top = "none"
    note = ""

    if WEIGHTS_PATH.exists():
        try:
            data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
            gen_at = str(data.get("generated_at") or "")
            if len(gen_at) >= 10:
                date_str = gen_at[:10]

            channels = data.get("channels") or {}
            c_langs = channels.get("languages") or []
            yt_elig = int(channels.get("total_videos", 0) or 0)
            yt_views = sum(int(x.get("total_views", 0) or 0) for x in c_langs)
            yt_top = _fmt_top(c_langs)

            pages = data.get("pages") or {}
            p_langs = pages.get("languages") or []
            fb_elig = int(pages.get("total_videos", 0) or 0)
            fb_views = sum(int(x.get("total_views", 0) or 0) for x in p_langs)
            fb_top = _fmt_top(p_langs)

            if outcome != "success":
                note = f"Audit step {outcome}"
            elif fb_views == 0 and yt_views == 0:
                note = "0 views on both YT and FB"
            elif fb_views == 0:
                note = "FB 0 views in video_insights"
            elif yt_views == 0:
                note = "YT 0 views"
        except Exception as exc:
            note = f"Parse error: {_strip_md(type(exc).__name__)}"
    else:
        note = "topic_weights.json missing"

    lines = [
        f"[hikmah-archive] Audit {status_word} | {date_str}",
        f"YT: {yt_elig} elig, {yt_views}v | Top: {yt_top}",
        f"FB: {fb_elig} elig, {fb_views}v | Top: {fb_top}",
    ]
    if note:
        lines.append(f"Note: {_strip_md(note)}")

    return "\n".join(lines)[:550]


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        print("Telegram secrets not configured; skipping notification.")
        return

    outcome = os.getenv("AUDIT_OUTCOME", "unknown").strip()
    msg = _build_message(outcome)
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": msg, "disable_web_page_preview": True},
            timeout=15,
        )
        print(f"Telegram notify status: HTTP {resp.status_code}")
    except Exception as exc:
        print(f"Telegram notify error: {type(exc).__name__}")


if __name__ == "__main__":
    main()
