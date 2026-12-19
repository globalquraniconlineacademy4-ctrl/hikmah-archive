# Hikmah Archive — 14-Platform Automated Halal Video Factory

An independent, fully automated documentary & short-form video factory for **Hikmah Archive** across **7 YouTube channels** and **7 Facebook pages** (`en`, `es`, `pt`, `fr`, `de`, `ja`, `ko`).

## Core Principles
- **Strictly Halal & Faceless:** Zero human faces, people, animals, or inappropriate visuals.
- **Zero Music / Zero Instruments:** Only dignified native voiceovers (`edge-tts`) and natural ambient SFX (`wind`, `rain`, `ocean`, `space`, `whoosh`) normalized to `-14 LUFS`.
- **Visual Aesthetic:** Dark Navy Blue (`#0A1128`) & Antique Golden (`#D4AF37`) Islamic architecture, calligraphy, manuscripts, astrolabes, and nature.
- **Smart Schedule (Option 1 — Balanced Global & Friday-Focused):**
  - Daily Short #1: `01:20 UTC` -> Publish `~07:30 UTC`
  - Daily Short #2: `13:20 UTC` -> Publish `~19:30 UTC`
  - Medium-Long (Tue & Fri): `04:40 UTC` -> Publish `~11:00 UTC`
  - Deep-Dive Long (Sun): `07:40 UTC` -> Publish `~14:00 UTC`

## Project Structure
- `config/channels.json` — 7-language channel & region configuration
- `engine/` — `config.py`, `db.py`, `script_generator.py`, `voice_synthesizer.py`, `media_fetcher.py`, `thumbnail_generator.py`, `audio_mixer.py`, `video_composer.py`, `publisher.py`, `pipeline.py`
- `.github/workflows/` — `generate_video.yml`, `publish_video.yml`, `upload_to_facebook.yml`
- `bot/telegram_status_bot.py` & `cloudflare_worker/status_bot_worker.js` — Live 14-platform `/check` monitoring
- `scripts/` — `auth_youtube_channels.py`, `auth_facebook_pages.py`, `live_status_checker.py`, `generate_ambient_sfx.py`
