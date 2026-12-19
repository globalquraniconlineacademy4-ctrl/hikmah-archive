"""Interactive Permanent Facebook Page Access Token Generator (Graph API v21.0)."""

from __future__ import annotations

import os
import requests
from dotenv import load_dotenv

from engine.config import BASE_DIR, get_channels

load_dotenv(BASE_DIR / ".env")
GRAPH = "https://graph.facebook.com/v21.0"


def main() -> None:
    app_id = os.getenv("FB_APP_ID", "").strip() or input("Enter FB_APP_ID: ").strip()
    app_secret = os.getenv("FB_APP_SECRET", "").strip() or input("Enter FB_APP_SECRET: ").strip()
    short_user_token = input("Paste short-lived User Access Token from Graph API Explorer: ").strip()

    # 1. Exchange for long-lived User Access Token
    r1 = requests.get(
        f"{GRAPH}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": short_user_token,
        },
        timeout=20,
    )
    r1.raise_for_status()
    long_user_token = r1.json()["access_token"]

    # 2. Fetch all managed pages (long-lived user token yields never-expiring page tokens)
    r2 = requests.get(
        f"{GRAPH}/me/accounts",
        params={"fields": "id,name,access_token", "limit": 50, "access_token": long_user_token},
        timeout=20,
    )
    r2.raise_for_status()
    pages = r2.json().get("data", [])

    print("\n=== Discovered Facebook Pages ===")
    for idx, p in enumerate(pages, start=1):
        print(f"{idx}. {p['name']} (ID: {p['id']})")

    channels = get_channels("all")
    out_lines = []
    print("\nMap each language channel to a Facebook Page number (or press Enter to skip):")
    for lang, ch in channels.items():
        choice = input(f"  {lang.upper()} ({ch['channel_name']}) -> Page #: ").strip()
        if not choice.isdigit():
            continue
        p = pages[int(choice) - 1]
        out_lines.append(f"{ch['fb_page_id_env']}={p['id']}")
        out_lines.append(f"{ch['fb_token_env']}={p['access_token']}")

    out_file = BASE_DIR / "facebook_tokens_export.txt"
    with open(out_file, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines) + "\n")
    print(f"\nSaved permanent Page IDs & Tokens to {out_file} (add to GitHub Secrets & delete locally).")


if __name__ == "__main__":
    main()
