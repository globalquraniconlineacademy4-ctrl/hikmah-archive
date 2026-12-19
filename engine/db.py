"""Database manager with Supabase primary backend and data/local_db.json offline fallback."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from engine.config import LOCAL_DB_PATH

try:
    from supabase import Client, create_client
except Exception:
    Client = Any  # type: ignore
    create_client = None  # type: ignore


class DatabaseManager:
    """Thread-safe persistence for topics, media deduplication, videos, locks, and logs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.supabase: Optional[Client] = None
        url = os.getenv("SUPABASE_URL", "").strip()
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if url and key and create_client is not None:
            try:
                self.supabase = create_client(url, key)
            except Exception as exc:
                print(f"[DB] Supabase init warning (using local fallback): {exc}")
                self.supabase = None

        LOCAL_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not LOCAL_DB_PATH.exists():
            self._write_local(
                {
                    "dashboard_settings": {
                        "brand": "Hikmah Archive",
                        "active_modes": ["short", "medium", "deep_dive"],
                        "halal_faceless": True,
                        "zero_music": True,
                    },
                    "used_topics": [],
                    "used_media_ids": [],
                    "videos": [],
                    "job_locks": {},
                    "activity_logs": [],
                }
            )

    def _read_local(self) -> Dict[str, Any]:
        with open(LOCAL_DB_PATH, "r", encoding="utf-8") as f:
            return json.load(f)

    def _write_local(self, data: Dict[str, Any]) -> None:
        with open(LOCAL_DB_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def get_used_topics(self, limit: int = 250) -> List[str]:
        topics: List[str] = []
        if self.supabase is not None:
            try:
                res = (
                    self.supabase.table("used_topics")
                    .select("topic_title")
                    .order("created_at", desc=True)
                    .limit(limit)
                    .execute()
                )
                topics.extend([r["topic_title"] for r in (res.data or []) if r.get("topic_title")])
            except Exception as exc:
                print(f"[DB] Supabase get_used_topics fallback: {exc}")

        with self._lock:
            local = self._read_local()
            for item in local.get("used_topics", []):
                title = item.get("topic_title") if isinstance(item, dict) else str(item)
                if title and title not in topics:
                    topics.append(title)
        return topics[:limit]

    def record_used_topic(self, topic_key: str, topic_title: str, category: str, video_mode: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        if self.supabase is not None:
            try:
                self.supabase.table("used_topics").upsert(
                    {
                        "topic_key": topic_key,
                        "topic_title": topic_title,
                        "category": category,
                        "video_mode": video_mode,
                        "created_at": now,
                    },
                    on_conflict="topic_key",
                ).execute()
            except Exception as exc:
                print(f"[DB] Supabase record_used_topic warning: {exc}")

        with self._lock:
            local = self._read_local()
            existing = {x.get("topic_key") for x in local.get("used_topics", []) if isinstance(x, dict)}
            if topic_key not in existing:
                local.setdefault("used_topics", []).append(
                    {
                        "topic_key": topic_key,
                        "topic_title": topic_title,
                        "category": category,
                        "video_mode": video_mode,
                        "created_at": now,
                    }
                )
                self._write_local(local)

    def get_used_media_ids(self, provider: str = "pixabay") -> set[str]:
        ids: set[str] = set()
        if self.supabase is not None:
            try:
                res = (
                    self.supabase.table("used_media_ids")
                    .select("media_id")
                    .eq("provider", provider)
                    .limit(2000)
                    .execute()
                )
                for r in res.data or []:
                    if r.get("media_id"):
                        ids.add(str(r["media_id"]))
            except Exception as exc:
                print(f"[DB] Supabase get_used_media_ids fallback: {exc}")

        with self._lock:
            local = self._read_local()
            for item in local.get("used_media_ids", []):
                if isinstance(item, dict) and item.get("provider") == provider:
                    ids.add(str(item.get("media_id")))
                elif isinstance(item, str):
                    ids.add(item)
        return ids

    def record_used_media_id(self, provider: str, media_id: str, query: str = "") -> None:
        now = datetime.now(timezone.utc).isoformat()
        media_id = str(media_id)
        if self.supabase is not None:
            try:
                self.supabase.table("used_media_ids").upsert(
                    {
                        "provider": provider,
                        "media_id": media_id,
                        "query": query,
                        "used_at": now,
                    },
                    on_conflict="provider,media_id",
                ).execute()
            except Exception as exc:
                print(f"[DB] Supabase record_used_media_id warning: {exc}")

        with self._lock:
            local = self._read_local()
            items = local.setdefault("used_media_ids", [])
            if not any(isinstance(x, dict) and x.get("media_id") == media_id and x.get("provider") == provider for x in items):
                items.append(
                    {
                        "provider": provider,
                        "media_id": media_id,
                        "query": query,
                        "used_at": now,
                    }
                )
                self._write_local(local)

    def record_video(self, record: Dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        payload = {**record, "created_at": record.get("created_at", now)}
        if self.supabase is not None:
            try:
                self.supabase.table("videos").insert(payload).execute()
            except Exception as exc:
                print(f"[DB] Supabase record_video warning: {exc}")

        with self._lock:
            local = self._read_local()
            local.setdefault("videos", []).append(payload)
            # Keep local file compact (last 500 video records)
            if len(local["videos"]) > 500:
                local["videos"] = local["videos"][-500:]
            self._write_local(local)

    def acquire_job_lock(self, lock_key: str, run_id: str, ttl_minutes: int = 330) -> bool:
        now = datetime.now(timezone.utc)
        expires = (now + timedelta(minutes=ttl_minutes)).isoformat()
        if self.supabase is not None:
            try:
                res = self.supabase.table("job_locks").select("*").eq("lock_key", lock_key).execute()
                rows = res.data or []
                if rows:
                    exp_str = rows[0].get("expires_at", "")
                    if exp_str and datetime.fromisoformat(exp_str.replace("Z", "+00:00")) > now:
                        return False
                self.supabase.table("job_locks").upsert(
                    {"lock_key": lock_key, "owner_run_id": run_id, "expires_at": expires},
                    on_conflict="lock_key",
                ).execute()
                return True
            except Exception as exc:
                print(f"[DB] Supabase acquire_job_lock warning: {exc}")
        return True

    def release_job_lock(self, lock_key: str, run_id: str) -> None:
        if self.supabase is not None:
            try:
                self.supabase.table("job_locks").delete().eq("lock_key", lock_key).eq("owner_run_id", run_id).execute()
            except Exception:
                pass

    def log_activity(self, run_id: str, level: str, module: str, message: str, metadata: Optional[dict] = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        entry = {
            "run_id": run_id,
            "level": level,
            "module": module,
            "message": message,
            "metadata": metadata or {},
            "created_at": now,
        }
        if self.supabase is not None:
            try:
                self.supabase.table("activity_logs").insert(entry).execute()
            except Exception:
                pass

        with self._lock:
            local = self._read_local()
            logs = local.setdefault("activity_logs", [])
            logs.append(entry)
            if len(logs) > 200:
                local["activity_logs"] = logs[-200:]
            self._write_local(local)
