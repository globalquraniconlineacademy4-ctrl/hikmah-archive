"""Interactive OAuth2 Refresh Token Generator for 7 Hikmah Archive YouTube Channels."""

from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow

from engine.config import BASE_DIR, get_channels

load_dotenv(BASE_DIR / ".env")

SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def main() -> None:
    client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        client_id = input("Enter YOUTUBE_CLIENT_ID: ").strip()
        client_secret = input("Enter YOUTUBE_CLIENT_SECRET: ").strip()

    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }

    channels = get_channels("all")
    tokens = {}
    print("\n=== Hikmah Archive: 7 YouTube Channels OAuth Setup ===\n")
    for lang, ch in channels.items():
        ans = input(f"Authorize {lang.upper()} ({ch['channel_name']})? [Y/n]: ").strip().lower()
        if ans == "n":
            continue
        flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
        creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
        tokens[ch["youtube_token_env"]] = creds.refresh_token
        print(f"OK -> {ch['youtube_token_env']}={creds.refresh_token}\n")

    out_file = BASE_DIR / "youtube_tokens_export.txt"
    with open(out_file, "w", encoding="utf-8") as f:
        for k, v in tokens.items():
            f.write(f"{k}={v}\n")
    print(f"Saved generated tokens to {out_file} (do NOT commit this file; add to GitHub Secrets & delete locally).")


if __name__ == "__main__":
    main()
