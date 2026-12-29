"""Send a concise non-secret Telegram summary for the weekly topic audit."""

from __future__ import annotations

import json
import os
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
WEIGHTS_PATH = BASE_DIR / "config" / "topic_weights.json"
REPORT_CANDIDATES = [
    BASE_DIR / "reports" / "topic_audit_latest.md",
    BASE_DIR / "reports" / "topic_audit_summary.md",
]


def _build_message(outcome: str) -> str:
    status_icon = "✅" if outcome == "success" else "❌"
    lines = [f"{status_icon} [hikmah-archive] Weekly Topic Audit ({outcome})"]

    if WEIGHTS_PATH.exists():
        try:
            data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
            pages = data.get("pages") or {}
            channels = data.get("channels") or {}

            p_langs = pages.get("languages") or []
            p_views = sum(int(x.get("total_views", 0)) for x in p_langs)
            p_top = ", ".join(
                f"{x['lang']}({x['total_views']})" for x in p_langs[:3]
            ) or "none"
            lines.append(
                f"Pages ({pages.get('total_videos', 0)} vids): top {p_top}"
            )
            if p_views == 0:
                lines.append("Note: FB pages currently show 0 views in video_insights.")

            c_langs = channels.get("languages") or []
            c_top = ", ".join(
                f"{x['lang']}({x['total_views']})" for x in c_langs[:3]
            ) or "none"
            c_weights = channels.get("category_weights") or {}
            top_cats = sorted(c_weights.items(), key=lambda kv: -kv[1])[:2]
            cat_str = ", ".join(f"{k}: {v:.0%}" for k, v in top_cats) or "none"
            lines.append(
                f"Channels ({channels.get('total_videos', 0)} vids): top {c_top}"
            )
            lines.append(f"Top YT categories: {cat_str}")
        except Exception as exc:
            lines.append(f"Weights parse warning: {str(exc)[:80]}")
    else:
        report_path = next((p for p in REPORT_CANDIDATES if p.exists()), None)
        if report_path:
            snippet = "\n".join(report_path.read_text(encoding="utf-8").splitlines()[:8])
            lines.append(snippet)
        else:
            lines.append("No audit report file found.")

    return "\n".join(lines)[:3800]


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
