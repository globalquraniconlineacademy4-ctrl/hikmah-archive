-- =====================================================================
-- Hikmah Archive - Supabase PostgreSQL Schema
-- =====================================================================

-- 1. Dashboard & System Settings
CREATE TABLE IF NOT EXISTS dashboard_settings (
    id TEXT PRIMARY KEY DEFAULT 'default',
    brand_name TEXT NOT NULL DEFAULT 'Hikmah Archive',
    halal_faceless BOOLEAN NOT NULL DEFAULT TRUE,
    zero_music BOOLEAN NOT NULL DEFAULT TRUE,
    active_modes JSONB NOT NULL DEFAULT '["short", "medium", "deep_dive"]'::jsonb,
    schedule_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO dashboard_settings (id, brand_name)
VALUES ('default', 'Hikmah Archive')
ON CONFLICT (id) DO NOTHING;

-- 2. Used Topics (Anti-Duplicate Engine)
CREATE TABLE IF NOT EXISTS used_topics (
    id BIGSERIAL PRIMARY KEY,
    topic_key TEXT UNIQUE NOT NULL,
    topic_title TEXT NOT NULL,
    category TEXT NOT NULL,
    video_mode TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_used_topics_created_at ON used_topics (created_at DESC);

-- 3. Videos Registry (14-Platform Tracking)
CREATE TABLE IF NOT EXISTS videos (
    id BIGSERIAL PRIMARY KEY,
    run_id TEXT NOT NULL,
    topic_key TEXT NOT NULL,
    language_code TEXT NOT NULL,
    region TEXT NOT NULL,
    video_mode TEXT NOT NULL,
    title TEXT NOT NULL,
    duration_sec DOUBLE PRECISION,
    youtube_video_id TEXT,
    youtube_url TEXT,
    youtube_publish_at TIMESTAMPTZ,
    facebook_video_id TEXT,
    facebook_url TEXT,
    facebook_publish_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'scheduled',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_videos_run_id ON videos (run_id);
CREATE INDEX IF NOT EXISTS idx_videos_lang_mode ON videos (language_code, video_mode);

-- 4. Used Media IDs (Pixabay / Stock Deduplication)
CREATE TABLE IF NOT EXISTS used_media_ids (
    id BIGSERIAL PRIMARY KEY,
    provider TEXT NOT NULL DEFAULT 'pixabay',
    media_id TEXT NOT NULL,
    query TEXT,
    used_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (provider, media_id)
);

-- 5. Distributed Job Locks (Prevent Overlapping Runs)
CREATE TABLE IF NOT EXISTS job_locks (
    lock_key TEXT PRIMARY KEY,
    owner_run_id TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Activity & Audit Logs
CREATE TABLE IF NOT EXISTS activity_logs (
    id BIGSERIAL PRIMARY KEY,
    run_id TEXT,
    level TEXT NOT NULL DEFAULT 'INFO',
    module TEXT NOT NULL,
    message TEXT NOT NULL,
    metadata JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_activity_logs_created_at ON activity_logs (created_at DESC);

-- 7. Storage Bucket for Temporary/Metadata Assets
INSERT INTO storage.buckets (id, name, public)
VALUES ('hikmah-media', 'hikmah-media', false)
ON CONFLICT (id) DO NOTHING;

-- 8. Ensure service_role has full access to public tables & sequences
GRANT USAGE ON SCHEMA public TO service_role;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO service_role;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO service_role;
