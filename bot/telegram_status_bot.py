"""Local Python Telegram Polling Bot for /check, /chack, /status, check, chack."""

from __future__ import annotations

import os
import time

import requests
from dotenv import load_dotenv

from engine.config import BASE_DIR
from scripts.live_status_checker import build_status_report

load_dotenv(BASE_DIR / ".env")

CHECK_TRIGGERS = {"/check", "/chack", "/status", "check", "chack"}


def run_polling_bot() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    allowed_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is missing.")

    api_base = f"https://api.telegram.org/bot{token}"
    offset = 0
    print("[TelegramBot] Listening for /check, /chack, /status...")

    while True:
        try:
            resp = requests.get(f"{api_base}/getUpdates", params={"offset": offset, "timeout": 30}, timeout=40)
            data = resp.json()
            for upd in data.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                chat_id = str(msg.get("chat", {}).get("id", ""))
                text = (msg.get("text") or "").strip().lower().split("@")[0]

                if allowed_chat and chat_id != allowed_chat:
                    continue

                if text in CHECK_TRIGGERS:
                    requests.post(
                        f"{api_base}/sendMessage",
                        json={"chat_id": chat_id, "text": "⏳ Fetching 14-platform live status..."},
                        timeout=15,
                    )
                    report = build_status_report()
                    requests.post(
                        f"{api_base}/sendMessage",
                        json={
                            "chat_id": chat_id,
                            "text": report[:4000],
                            "parse_mode": "Markdown",
                            "disable_web_page_preview": True,
                        },
                        timeout=20,
                    )
        except Exception as exc:
            print(f"[TelegramBot] Polling warning: {exc}")
            time.sleep(5)


if __name__ == "__main__":
    run_polling_bot()
