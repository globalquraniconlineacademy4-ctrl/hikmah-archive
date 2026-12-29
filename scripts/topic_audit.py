"""Full-archive dual-source audit for Hikmah Archive (7 FB Pages + 7 YT Channels).

Audits all historical videos (filtering out videos < 48h old), merges new metrics
into data/topic_audit_cache.json, ranks Pages and Channels independently using a
70% cumulative (views & retention) + 30% recent (7-14d momentum) blend, and writes
config/topic_weights.json (75% top performers / 25% exploration) plus a compact
non-secret summary in reports/topic_audit_summary.md.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from engine.config import get_channels
from scripts.live_status_checker import get_facebook_video_insights

CACHE_PATH = BASE_DIR / "data" / "topic_audit_cache.json"
LOCAL_DB_PATH = BASE_DIR / "data" / "local_db.json"
WEIGHTS_PATH = BASE_DIR / "config" / "topic_weights.json"
REPORT_PATH = BASE_DIR / "reports" / "topic_audit_summary.md"

GRAPH_BASE = "https://graph.facebook.com/v21.0"
MIN_AGE_HOURS = 48.0
RECENT_WINDOW_DAYS = 14.0
CUMULATIVE_WEIGHT = 0.70
MOMENTUM_WEIGHT = 0.30
TOP_EXPLOIT_SHARE = 0.75
EXPLORATION_SHARE = 0.25

DEFAULT_CATEGORIES = [
    "Islamic Golden Age",
    "Muslim Scientists & Inventions",
    "Islamic Architecture & Civilization",
    "Forgotten Scholars & Polymaths",
    "Sacred Knowledge & Manuscripts",
]


def _parse_iso_dt(raw: str) -> Optional[datetime]:
    if not raw:
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    elif re.match(r".*[+-]\d{4}$", s):
        s = s[:-2] + ":" + s[-2:]
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _parse_yt_duration_sec(iso: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _build_topic_lookup(local_db: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, str], Dict[str, str]]:
    """Return (fb_id->topic_key, yt_id->topic_key, topic_key->category) from local_db."""
    topic_to_cat: Dict[str, str] = {}
    topic_titles: Dict[str, str] = {}
    for t in local_db.get("used_topics", []):
        tk = (t.get("topic_key") or "").strip()
        cat = (t.get("category") or "Islamic Golden Age").strip()
        title = (t.get("topic_title") or "").strip()
        if tk:
            topic_to_cat[tk] = cat
            if title:
                topic_titles[tk] = title

    fb_to_topic: Dict[str, str] = {}
    yt_to_topic: Dict[str, str] = {}
    for v in local_db.get("videos", []):
        tk = (v.get("topic_key") or "").strip()
        if not tk:
            continue
        if v.get("facebook_video_id"):
            fb_to_topic[str(v["facebook_video_id"])] = tk
        if v.get("youtube_video_id"):
            yt_to_topic[str(v["youtube_video_id"])] = tk

    return fb_to_topic, yt_to_topic, topic_to_cat


def _infer_category(title: str, topic_key: str, topic_to_cat: Dict[str, str]) -> str:
    if topic_key and topic_key in topic_to_cat:
        return topic_to_cat[topic_key]
    low = (title or "").lower()
    if any(w in low for w in ("astrolabe", "algebra", "optics", "clock", "surgery", "medicine", "pi", "pulmonary", "algorithm", "astronomy", "chemistry")):
        return "Muslim Scientists & Inventions"
    if any(w in low for w in ("mosque", "alhambra", "samarkand", "cordoba", "architecture", "dome", "university", "qarawiyyin")):
        return "Islamic Architecture & Civilization"
    if any(w in low for w in ("manuscript", "library", "house of wisdom", "quran", "calligraphy")):
        return "Sacred Knowledge & Manuscripts"
    return "Islamic Golden Age"


def _fetch_all_fb_videos(page_id: str, token: str) -> List[Dict[str, Any]]:
    videos: List[Dict[str, Any]] = []
    url = f"{GRAPH_BASE}/{page_id}/videos"
    params: Optional[Dict[str, Any]] = {
        "fields": "id,title,description,created_time,length",
        "limit": 50,
        "access_token": token,
    }
    while url:
        resp = requests.get(url, params=params, timeout=20)
        if resp.status_code != 200:
            break
        payload = resp.json()
        videos.extend(payload.get("data") or [])
        next_url = (payload.get("paging") or {}).get("next")
        url = next_url
        params = None
    return videos


def _audit_facebook_pages(
    channels: Dict[str, Dict[str, Any]],
    cache_pages: Dict[str, Dict[str, Any]],
    fb_to_topic: Dict[str, str],
    topic_to_cat: Dict[str, str],
    now: datetime,
) -> Dict[str, Dict[str, Any]]:
    updated_cache = dict(cache_pages)
    for lang, ch in channels.items():
        page_id = os.getenv(ch["fb_page_id_env"], "").strip()
        token = os.getenv(ch["fb_token_env"], "").strip()
        if not (page_id and token):
            continue

        raw_videos = _fetch_all_fb_videos(page_id, token)
        for v in raw_videos:
            vid = str(v.get("id") or "").strip()
            if not vid:
                continue
            created_dt = _parse_iso_dt(v.get("created_time", ""))
            if not created_dt:
                continue
            age_hours = (now - created_dt).total_seconds() / 3600.0
            if age_hours < MIN_AGE_HOURS:
                continue

            prev = updated_cache.get(vid, {})
            last_fetched = _parse_iso_dt(prev.get("last_fetched_at", ""))
            age_days = age_hours / 24.0
            # Always fetch if uncached or if video is <= 30d old or cache > 6 days old
            needs_refresh = (
                not prev
                or last_fetched is None
                or age_days <= 30.0
                or (now - last_fetched).total_seconds() >= 6 * 86400
            )

            if needs_refresh:
                vi = get_facebook_video_insights(vid, token)
                if vi.get("ok"):
                    metrics = vi.get("metrics") or {}
                    views = int(metrics.get("total_video_views", 0) or 0)
                    impressions = int(metrics.get("total_video_impressions", 0) or 0)
                    avg_ms = float(metrics.get("total_video_avg_time_watched", 0) or 0)
                    length_sec = float(v.get("length") or 0) or float(prev.get("length_sec") or 0)
                    retention = min(1.0, (avg_ms / 1000.0) / length_sec) if length_sec > 0 else (
                        min(1.0, views / impressions) if impressions > 0 else 0.0
                    )
                    prev_views = int(prev.get("views", views))
                    prev_dt = last_fetched or created_dt
                    days_delta = max(1.0, (now - prev_dt).total_seconds() / 86400.0)
                    if age_days <= RECENT_WINDOW_DAYS:
                        recent_velocity = views / max(1.0, age_days)
                    else:
                        recent_velocity = max(0, views - prev_views) / days_delta

                    title = (v.get("title") or prev.get("title") or "").strip()
                    tk = fb_to_topic.get(vid) or prev.get("topic_key") or ""
                    cat = _infer_category(title, tk, topic_to_cat)

                    updated_cache[vid] = {
                        "video_id": vid,
                        "lang": lang,
                        "page_id": page_id,
                        "title": title[:140],
                        "topic_key": tk,
                        "category": cat,
                        "created_at": created_dt.isoformat(),
                        "age_days": round(age_days, 2),
                        "length_sec": round(length_sec, 1),
                        "views": views,
                        "impressions": impressions,
                        "avg_time_watched_sec": round(avg_ms / 1000.0, 2),
                        "retention_ratio": round(retention, 4),
                        "recent_velocity": round(recent_velocity, 3),
                        "last_fetched_at": now.isoformat(),
                    }
    return updated_cache


def _audit_youtube_channels(
    channels: Dict[str, Dict[str, Any]],
    cache_yt: Dict[str, Dict[str, Any]],
    yt_to_topic: Dict[str, str],
    topic_to_cat: Dict[str, str],
    now: datetime,
) -> Dict[str, Dict[str, Any]]:
    updated_cache = dict(cache_yt)
    client_id = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
    if not (client_id and client_secret):
        return updated_cache

    for lang, ch in channels.items():
        refresh_token = os.getenv(ch["youtube_token_env"], "").strip()
        if not refresh_token:
            continue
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
            ch_res = yt.channels().list(part="contentDetails", mine=True).execute()
            items = ch_res.get("items") or []
            if not items:
                continue
            uploads_id = items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            if not uploads_id:
                continue

            video_ids: List[str] = []
            page_token: Optional[str] = None
            while True:
                pl = yt.playlistItems().list(
                    part="contentDetails",
                    playlistId=uploads_id,
                    maxResults=50,
                    pageToken=page_token,
                ).execute()
                for item in pl.get("items", []):
                    vid = (item.get("contentDetails") or {}).get("videoId")
                    if vid:
                        video_ids.append(vid)
                page_token = pl.get("nextPageToken")
                if not page_token:
                    break

            for i in range(0, len(video_ids), 50):
                batch = video_ids[i : i + 50]
                v_res = yt.videos().list(
                    part="snippet,contentDetails,statistics",
                    id=",".join(batch),
                ).execute()
                for v in v_res.get("items", []):
                    vid = str(v.get("id") or "")
                    snippet = v.get("snippet") or {}
                    stats = v.get("statistics") or {}
                    cd = v.get("contentDetails") or {}
                    created_dt = _parse_iso_dt(snippet.get("publishedAt", ""))
                    if not created_dt:
                        continue
                    age_hours = (now - created_dt).total_seconds() / 3600.0
                    if age_hours < MIN_AGE_HOURS:
                        continue

                    age_days = age_hours / 24.0
                    views = int(stats.get("viewCount", 0) or 0)
                    likes = int(stats.get("likeCount", 0) or 0)
                    comments = int(stats.get("commentCount", 0) or 0)
                    dur_sec = _parse_yt_duration_sec(cd.get("duration", ""))
                    # Engagement-weighted retention proxy for YouTube Data API v3
                    eng_rate = min(1.0, (likes * 2 + comments * 5) / max(1, views))

                    prev = updated_cache.get(vid, {})
                    prev_views = int(prev.get("views", views))
                    prev_dt = _parse_iso_dt(prev.get("last_fetched_at", "")) or created_dt
                    days_delta = max(1.0, (now - prev_dt).total_seconds() / 86400.0)
                    if age_days <= RECENT_WINDOW_DAYS:
                        recent_velocity = views / max(1.0, age_days)
                    else:
                        recent_velocity = max(0, views - prev_views) / days_delta

                    title = (snippet.get("title") or "").strip()
                    tk = yt_to_topic.get(vid) or prev.get("topic_key") or ""
                    cat = _infer_category(title, tk, topic_to_cat)

                    updated_cache[vid] = {
                        "video_id": vid,
                        "lang": lang,
                        "title": title[:140],
                        "topic_key": tk,
                        "category": cat,
                        "created_at": created_dt.isoformat(),
                        "age_days": round(age_days, 2),
                        "length_sec": dur_sec,
                        "views": views,
                        "likes": likes,
                        "comments": comments,
                        "retention_proxy": round(eng_rate, 4),
                        "recent_velocity": round(recent_velocity, 3),
                        "last_fetched_at": now.isoformat(),
                    }
        except Exception as exc:
            print(f"[YT:{lang}] warning: {str(exc)[:100]}")
    return updated_cache


def _score_and_rank(records: List[Dict[str, Any]], retention_key: str) -> Dict[str, Any]:
    """Independently score languages and categories using 70% cumulative + 30% momentum."""
    if not records:
        return {"total_videos": 0, "languages": [], "categories": [], "category_weights": {}}

    max_views = max((r.get("views", 0) for r in records), default=1) or 1
    max_vel = max((r.get("recent_velocity", 0.0) for r in records), default=1.0) or 1.0

    scored: List[Dict[str, Any]] = []
    for r in records:
        norm_views = r.get("views", 0) / max_views
        ret = min(1.0, float(r.get(retention_key, 0.0) or 0.0))
        cum_score = 0.65 * norm_views + 0.35 * ret
        mom_score = float(r.get("recent_velocity", 0.0) or 0.0) / max_vel
        blend = CUMULATIVE_WEIGHT * cum_score + MOMENTUM_WEIGHT * mom_score
        scored.append({**r, "blended_score": round(blend, 4)})

    by_lang: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_cat: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in scored:
        by_lang[r["lang"]].append(r)
        by_cat[r["category"]].append(r)

    lang_rows = []
    for lang, items in by_lang.items():
        avg_score = sum(x["blended_score"] for x in items) / len(items)
        lang_rows.append({
            "lang": lang,
            "videos": len(items),
            "total_views": sum(x.get("views", 0) for x in items),
            "avg_blended_score": round(avg_score, 4),
        })
    lang_rows.sort(key=lambda x: (-x["avg_blended_score"], -x["total_views"]))

    cat_rows = []
    for cat in sorted(set(DEFAULT_CATEGORIES) | set(by_cat.keys())):
        items = by_cat.get(cat, [])
        if items:
            avg_score = sum(x["blended_score"] for x in items) / len(items)
            tot_views = sum(x.get("views", 0) for x in items)
        else:
            avg_score = 0.0
            tot_views = 0
        cat_rows.append({
            "category": cat,
            "videos": len(items),
            "total_views": tot_views,
            "avg_blended_score": round(avg_score, 4),
        })
    cat_rows.sort(key=lambda x: (-x["avg_blended_score"], -x["total_views"], x["category"]))

    # 75% top performers / 25% exploration rule-based weights
    top_cats = [c for c in cat_rows if c["videos"] > 0][:3] or cat_rows[:2]
    exp_cats = [c for c in cat_rows if c not in top_cats] or cat_rows[-2:]
    top_score_sum = sum(max(0.01, c["avg_blended_score"]) for c in top_cats)
    weights: Dict[str, float] = {}
    for c in top_cats:
        weights[c["category"]] = round(
            TOP_EXPLOIT_SHARE * (max(0.01, c["avg_blended_score"]) / top_score_sum), 4
        )
    exp_each = round(EXPLORATION_SHARE / len(exp_cats), 4)
    for c in exp_cats:
        weights[c["category"]] = round(weights.get(c["category"], 0.0) + exp_each, 4)

    return {
        "total_videos": len(records),
        "languages": lang_rows,
        "categories": cat_rows,
        "category_weights": weights,
    }


def main() -> None:
    env_path = BASE_DIR / ".env"
    if env_path.exists():
        load_dotenv(env_path, override=False)

    now = datetime.now(timezone.utc)
    channels = get_channels("all")
    local_db = _load_json(LOCAL_DB_PATH, {})
    cache = _load_json(CACHE_PATH, {"facebook_pages": {}, "youtube_channels": {}})
    fb_to_topic, yt_to_topic, topic_to_cat = _build_topic_lookup(local_db)

    fb_cache = _audit_facebook_pages(
        channels, cache.get("facebook_pages", {}), fb_to_topic, topic_to_cat, now
    )
    yt_cache = _audit_youtube_channels(
        channels, cache.get("youtube_channels", {}), yt_to_topic, topic_to_cat, now
    )

    new_cache = {
        "updated_at": now.isoformat(),
        "min_age_hours": MIN_AGE_HOURS,
        "facebook_pages": fb_cache,
        "youtube_channels": yt_cache,
    }
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(new_cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    pages_rank = _score_and_rank(list(fb_cache.values()), "retention_ratio")
    channels_rank = _score_and_rank(list(yt_cache.values()), "retention_proxy")

    weights_payload = {
        "project": "hikmah-archive",
        "generated_at": now.isoformat(),
        "policy": {
            "cumulative_weight": CUMULATIVE_WEIGHT,
            "momentum_weight": MOMENTUM_WEIGHT,
            "top_performers_share": TOP_EXPLOIT_SHARE,
            "exploration_share": EXPLORATION_SHARE,
            "min_age_hours": MIN_AGE_HOURS,
        },
        "pages": pages_rank,
        "channels": channels_rank,
    }
    WEIGHTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEIGHTS_PATH.write_text(json.dumps(weights_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    lines = [
        "# Hikmah Archive — Dual-Source Topic & Performance Audit",
        f"- Updated: `{now.strftime('%Y-%m-%d %H:%M UTC')}`",
        f"- Filter: videos `>= {int(MIN_AGE_HOURS)}h` old | Blend: `70%` cumulative + `30%` recent momentum | Weights: `75%` top / `25%` exploration",
        "",
        f"## Facebook Pages (7 Languages) — {pages_rank['total_videos']} Audited Videos",
        "| Rank | Lang | Videos | Total Views | Blended Score |",
        "| ---: | :--- | ---: | ---: | ---: |",
    ]
    for idx, row in enumerate(pages_rank["languages"], 1):
        lines.append(f"| {idx} | `{row['lang']}` | {row['videos']} | {row['total_views']} | {row['avg_blended_score']} |")

    lines.extend([
        "",
        "### Page Category Weights (75% Top / 25% Explore)",
        "| Category | Videos | Views | Weight |",
        "| :--- | ---: | ---: | ---: |",
    ])
    for c in pages_rank["categories"]:
        w = pages_rank["category_weights"].get(c["category"], 0.0)
        lines.append(f"| {c['category']} | {c['videos']} | {c['total_views']} | {w:.2%} |")

    lines.extend([
        "",
        f"## YouTube Channels (7 Languages) — {channels_rank['total_videos']} Audited Videos",
        "| Rank | Lang | Videos | Total Views | Blended Score |",
        "| ---: | :--- | ---: | ---: | ---: |",
    ])
    for idx, row in enumerate(channels_rank["languages"], 1):
        lines.append(f"| {idx} | `{row['lang']}` | {row['videos']} | {row['total_views']} | {row['avg_blended_score']} |")

    lines.extend([
        "",
        "### Channel Category Weights (75% Top / 25% Explore)",
        "| Category | Videos | Views | Weight |",
        "| :--- | ---: | ---: | ---: |",
    ])
    for c in channels_rank["categories"]:
        w = channels_rank["category_weights"].get(c["category"], 0.0)
        lines.append(f"| {c['category']} | {c['videos']} | {c['total_views']} | {w:.2%} |")

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Audit complete: FB={pages_rank['total_videos']} videos, YT={channels_rank['total_videos']} videos")


if __name__ == "__main__":
    main()
