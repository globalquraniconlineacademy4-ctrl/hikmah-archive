"""Gemini-powered script generator with anti-duplicate topic engine and 7-language native localization."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

import requests
from google import genai
from google.genai import types

from engine.config import (
    BRAND_NAME,
    FORMAT_SPECS,
    HALAL_NICHE_CATEGORIES,
    get_channels,
)


class ScriptGenerator:
    """Generates historically grounded, Strictly Halal & Faceless scripts in 7 languages."""

    def __init__(self) -> None:
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is missing in environment.")
        self.client = genai.Client(api_key=api_key)
        self.model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

    @staticmethod
    def _extract_json_obj(text: str) -> Dict[str, Any]:
        cleaned = (text or "").strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            if m:
                return json.loads(m.group(0))
            raise

    def _call_cloudflare_json(self, prompt: str, temperature: float = 0.55) -> Dict[str, Any]:
        account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
        api_token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
        if not (account_id and api_token):
            raise RuntimeError("Cloudflare AI credentials not configured for fallback.")

        cf_models = [
            "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
            "@cf/meta/llama-3.1-70b-instruct",
        ]
        last_err: Optional[Exception] = None
        for cf_model in cf_models:
            try:
                resp = requests.post(
                    f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{cf_model}",
                    headers={"Authorization": f"Bearer {api_token}"},
                    json={
                        "messages": [
                            {
                                "role": "system",
                                "content": "You are a precise JSON generator. Return ONLY valid JSON matching the requested schema, with no markdown fences or commentary.",
                            },
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": temperature,
                        "max_tokens": 4096,
                    },
                    timeout=90,
                )
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                result = resp.json().get("result") or {}
                raw_text = result.get("response") or ""
                if isinstance(raw_text, dict):
                    return raw_text
                return self._extract_json_obj(str(raw_text))
            except Exception as exc:
                last_err = exc
                print(f"[ScriptGen] Cloudflare fallback ({cf_model}) failed: {exc}")
        raise RuntimeError(f"Cloudflare JSON fallback failed: {last_err}")

    def _call_gemini_json(self, prompt: str, temperature: float = 0.65, retries: int = 7) -> Dict[str, Any]:
        fallback_models = [
            self.model,
            "gemini-3.5-flash",
            "gemini-2.5-flash",
            "gemini-2.5-flash-lite",
            "gemini-3.1-flash-lite",
        ]
        # Deduplicate while preserving order
        models_to_try = list(dict.fromkeys(m for m in fallback_models if m))
        last_err: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            model_name = models_to_try[(attempt - 1) % len(models_to_try)]
            try:
                resp = self.client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=temperature,
                        response_mime_type="application/json",
                        max_output_tokens=8192,
                    ),
                )
                data = self._extract_json_obj(resp.text or "")
                time.sleep(0.8)  # Gentle RPM pacing across multi-language batches
                return data
            except Exception as exc:
                last_err = exc
                err_str = str(exc)
                print(f"[ScriptGen] Gemini attempt {attempt}/{retries} ({model_name}) failed: {exc}")
                is_rate_limit = "429" in err_str or "RESOURCE_EXHAUSTED" in err_str
                if is_rate_limit:
                    m_delay = re.search(r"retry\s*(?:in|Delay[\"']?\s*:\s*[\"']?)\s*(\d+(?:\.\d+)?)\s*s", err_str, re.IGNORECASE)
                    wait_sec = float(m_delay.group(1)) + 2.0 if m_delay else min(65.0, 12.0 * attempt)
                else:
                    wait_sec = min(15.0, 3.0 * attempt)
                time.sleep(wait_sec)

        # Last-resort fallback to Cloudflare Workers AI if Gemini quota is exhausted
        try:
            print("[ScriptGen] Gemini exhausted; switching to Cloudflare Workers AI fallback...")
            return self._call_cloudflare_json(prompt, temperature=temperature)
        except Exception as cf_exc:
            raise RuntimeError(f"Gemini JSON generation failed after {retries} attempts: {last_err} | CF fallback: {cf_exc}")

    HOOK_STYLES = (
        ("CURIOSITY_GAP", "Open Scene 1 (first 2 seconds) with a paradoxical 'How did they do it?' question or impossible pre-modern feat (e.g., 'Without satellites, how did one 11th-century scholar measure the Earth from a mountain?')."),
        ("BOLD_FACT", "Open Scene 1 (first 2 seconds) with a sharp, verified time-contrast fact (e.g., '1,000 years before modern aviation...' or '800 years before programmable machines...')."),
        ("STORY_CLIFFHANGER", "Open Scene 1 (first 2 seconds) mid-scene at a high-stakes historical turning point or sealed manuscript discovery that withholds the resolution until the final scenes."),
        ("SERIES_PART", "Frame this video as a focused 'Part 1' or standalone installment in a cohesive Golden Age series (e.g., 'Forgotten Wonders — Part 1: ...') and invite viewers to follow for the next chapter."),
    )

    def generate_master_topic_and_script(
        self,
        mode: str,
        used_topics: List[str],
        custom_topic: str = "",
    ) -> Dict[str, Any]:
        """Generate a unique English master topic, verified historical facts, and scene-by-scene script."""
        spec = FORMAT_SPECS[mode]
        forbidden_block = "\n".join(f"- {t}" for t in used_topics[:150]) or "- (none yet)"
        categories_str = ", ".join(HALAL_NICHE_CATEGORIES)
        hook_name, hook_directive = self.HOOK_STYLES[len(used_topics) % len(self.HOOK_STYLES)]

        topic_instruction = (
            f"Use this exact requested topic: '{custom_topic}'."
            if custom_topic.strip()
            else (
                f"Choose ONE fresh, high-retention topic from: {categories_str}. "
                "Prioritize proven winning angles: forgotten Islamic inventions/engineering, "
                "pre-modern scientific breakthroughs (astronomy, optics, medicine, cartography), "
                "or secret architectural marvels (domes, acoustics, ancient bridges/mosques)."
            )
        )

        prompt = f"""
You are the lead historian and scriptwriter for '{BRAND_NAME}', a dignified documentary brand.

MANDATORY RULES (STRICTLY HALAL, FACELESS & ACCURATE):
1. {topic_instruction}
2. NEVER repeat or closely overlap any topic in this FORBIDDEN LIST:
{forbidden_block}
3. ACCURACY: Use ONLY verified facts from the Qur'an, Sahih Hadith, or established academic/Islamic history (e.g., House of Wisdom, Al-Khwarizmi, Ibn al-Haytham, Fatima al-Fihri, Al-Jazari, Cordoba, Samarkand, Ottoman architecture, etc.). Zero fabricated stories, zero exaggeration, zero clickbait.
4. STRICTLY FACELESS VISUALS: Every scene's `visual_prompt` (including legacy/ending scenes) MUST depict ONLY inanimate, dignified Islamic/historical subjects matching that exact sentence: geometric domes, historic mosques, illuminated Arabic calligraphy, ancient parchment manuscripts, brass astrolabes, fountains, or ancient maps.
   - NEVER include humans, faces, silhouettes, animals, backpacks, mountains/hiking, modern stairs/escalators, pipe lamps, lightbulbs, typewriters, ship wheels/nautical compasses, pagoda, torii, east asian gate, lantern, bamboo temple, generic courtyard, or neon/color-bar/glitch effects in `visual_prompt` or `pixabay_query`.
   - Use Dark Navy Blue (#0A1128) and Antique Gold (#D4AF37) cinematic lighting cues.
5. AMBIENT AUDIO: For each scene, pick `ambient_sfx` ONLY from: "wind", "rain", "ocean", "space", "whoosh". (NO music, NO instruments).
6. HIGH-RETENTION HOOK ({hook_name}) & CLOSING COMMENT-CTA RULES:
   - STRICTLY BANNED INTROS: NEVER start Scene 1 with generic filler like "Welcome back", "Today we will talk about", "In this video", "Hello everyone", or "Let's explore".
   - SCENE 1 PATTERN-BREAK HOOK (first 3 seconds): {hook_directive} Open with a sharp visual+audio pattern break (startling fact or number in 8-12 words) to stop the scroll immediately.
   - NO END-LOOP REPETITION: NEVER repeat, paraphrase, or echo Scene 1's opening question or any middle scene in the final scene! Duplicated opening, middle, or closing audio/text is strictly forbidden.
   - FINAL 3-5 SECONDS COMMENT-CTA & NEXT EPISODE: End the final scene with a concise takeaway, a clear comment prompt (e.g., asking viewers which forgotten invention to cover next), and a next-episode/series follow tease.
7. THUMBNAIL RULES (CLEAN & 2-4 WORDS):
   - `thumbnail_headline`: Strictly 2 to 4 punchy words that COMPLEMENT (never copy) `topic_title`.
   - `thumbnail_prompt`: ONE clear, uncluttered focal subject (e.g., a single brass astrolabe, an illuminated manuscript, a lone grand arch) with dramatic, dignified lighting and varied mood (twilight indigo, warm lantern amber, starlit silhouette, or golden dawn) so thumbnails never look repetitive.
8. LENGTH & STRUCTURE for mode '{mode}':
   - Target word count: {spec.min_words} to {spec.max_words} words total across narration.
   - Scene count: {spec.min_scenes} to {spec.max_scenes} scenes.
   - Tone: Calm, awe-inspiring, scholarly, dignified.

Return strict JSON with this exact schema:
{{
  "topic_key": "short-kebab-case-slug",
  "topic_title": "Clear English Topic Title",
  "hook_banner": "4 to 6 word curiosity hook for top of video",
  "category": "One of {categories_str}",
  "historical_sources": ["Source 1", "Source 2"],
  "thumbnail_headline": "Strictly 2 to 4 punchy words (never copy topic_title)",
  "thumbnail_prompt": "One clear uncluttered focal subject, dramatic dignified lighting, Dark Navy Blue and Antique Gold, no people, no animals, no text",
  "scenes": [
    {{
      "scene_number": 1,
      "era_label": "SHORT YEAR OR PLACE (e.g. 820 CE • BAGHDAD)",
      "narration": "Narration text for this scene...",
      "visual_prompt": "Detailed faceless architectural/manuscript/nature scene prompt...",
      "pixabay_query": "2-3 simple English keywords for faceless stock photo fallback (e.g. islamic architecture mosque)",
      "ambient_sfx": "wind"
    }}
  ]
}}
"""
        data = self._call_gemini_json(prompt, temperature=0.6)
        if not data.get("scenes"):
            raise ValueError("Master script returned no scenes.")

        # Long-form guardrail: ensure medium (1200-1800 words) and deep_dive (4500-6000 words) never shrink
        if mode in ("medium", "deep_dive"):
            data["scenes"] = self._ensure_long_form_length(data, mode)

        data["scenes"] = self._dedup_closing_scene(
            data["scenes"],
            "Comment below which forgotten scholar we should uncover next, and follow Hikmah Archive for Part 2.",
        )
        return data

    @staticmethod
    def _dedup_closing_scene(scenes: List[Dict[str, Any]], fallback_cta: str) -> List[Dict[str, Any]]:
        """Prevent the final scene from repeating Scene 1 or any middle scene's text/question."""
        if len(scenes) < 2:
            return scenes
        last_txt = (scenes[-1].get("narration") or "").strip()
        if not last_txt:
            scenes[-1]["narration"] = fallback_cta
            return scenes

        last_words = set(re.findall(r"\w+", last_txt.lower()))
        for earlier in scenes[:-1]:
            e_txt = (earlier.get("narration") or "").strip()
            if not e_txt:
                continue
            e_words = set(re.findall(r"\w+", e_txt.lower()))
            overlap = len(e_words & last_words) / max(1, min(len(e_words), len(last_words)))
            if overlap >= 0.55 or (e_txt.endswith("?") and e_txt.lower() in last_txt.lower()):
                scenes[-1]["narration"] = fallback_cta
                break
        return scenes

    @staticmethod
    def _count_words(scenes: List[Dict[str, Any]]) -> int:
        return sum(len((s.get("narration") or "").split()) for s in scenes)

    def _ensure_long_form_length(self, master: Dict[str, Any], mode: str) -> List[Dict[str, Any]]:
        """Expand long-form documentary chapter-by-chapter if initial draft is below target word count."""
        spec = FORMAT_SPECS[mode]
        scenes = list(master.get("scenes") or [])
        cur_words = self._count_words(scenes)
        if cur_words >= spec.min_words:
            return scenes

        print(f"[ScriptGen:{mode}] Initial draft has {cur_words} words (< {spec.min_words}); expanding by chapters...")
        max_chapters = 6 if mode == "medium" else 14
        scenes_per_chapter = 6 if mode == "medium" else 8
        words_per_chapter = 280 if mode == "medium" else 440

        for ch_idx in range(1, max_chapters + 1):
            cur_words = self._count_words(scenes)
            if cur_words >= spec.min_words:
                break
            next_scene_num = len(scenes) + 1
            prev_summary = " ".join((s.get("narration") or "")[:120] for s in scenes[-3:])
            exp_prompt = f"""
Continue the dignified Islamic documentary "{master['topic_title']}" (Category: {master.get('category', 'Islamic History')}).
Sources: {", ".join(master.get("historical_sources", []))}
Previous context: {prev_summary}

Write CHAPTER {ch_idx} as {scenes_per_chapter} new scenes (starting at scene_number {next_scene_num}).
REQUIREMENTS:
- Total narration for THIS chapter MUST be {words_per_chapter} to {words_per_chapter + 120} words (roughly 45-65 words per scene).
- Use ONLY verified historical/Islamic facts; zero filler, zero repetition of earlier scenes.
- Strictly faceless visual_prompt (architecture, manuscripts, calligraphy, astrolabes, maps, nature; Dark Navy & Antique Gold).
- ambient_sfx ONLY from: "wind", "rain", "ocean", "space", "whoosh".

Return strict JSON:
{{
  "scenes": [
    {{
      "scene_number": {next_scene_num},
      "era_label": "SHORT YEAR OR PLACE",
      "narration": "Detailed 45-65 word scholarly narration...",
      "visual_prompt": "Detailed faceless visual prompt...",
      "pixabay_query": "2-3 faceless keywords",
      "ambient_sfx": "wind"
    }}
  ]
}}
"""
            try:
                chunk = self._call_gemini_json(exp_prompt, temperature=0.6)
                new_scenes = chunk.get("scenes") or []
                for idx, sc in enumerate(new_scenes):
                    sc["scene_number"] = len(scenes) + 1
                    scenes.append(sc)
            except Exception as exc:
                print(f"[ScriptGen:{mode}] Chapter {ch_idx} expansion warning: {exc}")
                break

        print(f"[ScriptGen:{mode}] Final expanded script: {len(scenes)} scenes, {self._count_words(scenes)} words")
        return scenes

    def localize_script(self, master: Dict[str, Any], lang_code: str, mode: str) -> Dict[str, Any]:
        """Natively localize narration, title, description, tags, and thumbnail headline for a target channel."""
        channels = get_channels("all")
        ch = channels[lang_code]
        spec = FORMAT_SPECS[mode]

        if lang_code == "en":
            meta_prompt = f"""
Create YouTube & Facebook metadata for '{ch['channel_name']}' in English for this topic: "{master['topic_title']}".
Category: {master['category']}
Sources: {", ".join(master.get("historical_sources", []))}
Mode: {mode} ({'Shorts/Reels' if spec.is_short else 'Long-form documentary'})
Include CTA: "{ch['cta_short'] if spec.is_short else ch['cta_long']}"

Return strict JSON:
{{
  "title": "Dignified, hook-rich title under 90 chars (no clickbait)",
  "description": "Engaging 2-3 paragraph description citing historical context and CTA (do not put hashtags here; they go in the hashtags array)",
  "tags": ["tag1", "tag2", "... up to 15 tags"],
  "hashtags": ["#HikmahArchive", "3 to 4 topic-specific niche hashtags"],
  "thumbnail_headline": "Strictly 2 to 4 punchy words complementing the title (never copy the title)"
}}
"""
            meta = self._call_gemini_json(meta_prompt, temperature=0.5)
            return {
                "language_code": "en",
                "channel_name": ch["channel_name"],
                "title": meta["title"],
                "hook_banner": master.get("hook_banner", meta["title"][:45]),
                "description": meta["description"],
                "tags": meta.get("tags", []),
                "hashtags": meta.get("hashtags", ch["default_hashtags"]),
                "thumbnail_headline": meta.get("thumbnail_headline", master.get("thumbnail_headline", "")),
                "scenes": master["scenes"],
            }

        narrations = [
            {
                "scene_number": s["scene_number"],
                "era_label": s.get("era_label", ""),
                "narration": s["narration"],
            }
            for s in master["scenes"]
        ]
        batch_size = 20
        first_batch = narrations[:batch_size]
        loc_prompt = f"""
You are a native {ch['language_name']} documentary writer for '{ch['channel_name']}'.
Translate and NATIVELY ADAPT (not robotic literal translation) the following script and metadata into natural, dignified {ch['language_name']}.

RULES:
- Keep the exact same number of scenes ({len(first_batch)}) and preserve all historical facts, Qur'an/Hadith references, and scholarly dignity.
- SCENE 1 HOOK: Do NOT translate word-for-word! Craft a natural, dignified, spoken {ch['language_name']} pattern-break hook for Scene 1 (no generic "Welcome/In this video" intros) that sparks immediate curiosity in the first 3 seconds.
- NO END REPETITION & FINAL COMMENT-CTA: Never repeat Scene 1 or any middle scene at the end. Ensure the final scene (including LEGACY/HÉRITAGE/유산 scenes) ends with a natural {ch['language_name']} comment-CTA and next-episode series tease.
- Preserve full narration depth and sentence count—NEVER summarize or shorten scenes.
- Include CTA naturally in description: "{ch['cta_short'] if spec.is_short else ch['cta_long']}"
- Generate a short, complementary `thumbnail_headline` of strictly 2 to 4 punchy words in {ch['language_name']} (never copy the title).

Master Title: {master['topic_title']}
Master Thumbnail Headline: {master.get('thumbnail_headline', '')}
Master Scenes JSON:
{json.dumps(first_batch, ensure_ascii=False)}

Return strict JSON:
{{
  "title": "Native hook-rich title in {ch['language_name']} under 90 chars",
  "hook_banner": "4 to 6 word curiosity hook in {ch['language_name']} for top of video",
  "description": "Native 2-3 paragraph description with CTA (do not put hashtags here; they go in the hashtags array)",
  "tags": ["high-search native tag 1 in {ch['language_name']}", "native tag 2", "... up to 15 local SEO tags"],
  "hashtags": ["#HikmahArchive", "3 to 4 high-reach NATIVE {ch['language_name']} hashtags (in {ch['language_name']} script, NOT English) tailored to {ch['language_name']} audiences"],
  "thumbnail_headline": "Strictly 2 to 4 punchy words in {ch['language_name']} (never copy title)",
  "scenes": [
    {{
      "scene_number": 1,
      "era_label": "Short year/place in {ch['language_name']} (max 24 chars)",
      "narration": "Native {ch['language_name']} narration..."
    }}
  ]
}}
"""
        loc = self._call_gemini_json(loc_prompt, temperature=0.55)
        loc_map = {int(s["scene_number"]): s for s in loc.get("scenes", []) if "scene_number" in s}

        # Translate remaining scenes in batches of 20 so long-form scripts are never truncated
        for start in range(batch_size, len(narrations), batch_size):
            batch = narrations[start : start + batch_size]
            batch_prompt = f"""
You are a native {ch['language_name']} documentary writer for '{ch['channel_name']}'.
Translate and NATIVELY ADAPT these {len(batch)} scenes into natural, dignified {ch['language_name']}.
Preserve every historical fact and full narration length—do NOT summarize. Keep exact `scene_number` values.

Scenes JSON:
{json.dumps(batch, ensure_ascii=False)}

Return strict JSON:
{{
  "scenes": [
    {{
      "scene_number": {batch[0]['scene_number']},
      "era_label": "Short year/place in {ch['language_name']} (max 24 chars)",
      "narration": "Full native {ch['language_name']} narration..."
    }}
  ]
}}
"""
            batch_loc = self._call_gemini_json(batch_prompt, temperature=0.55)
            for s in batch_loc.get("scenes", []):
                if "scene_number" in s:
                    loc_map[int(s["scene_number"])] = s

        merged_scenes = []
        for idx, orig in enumerate(master["scenes"], start=1):
            sn = int(orig.get("scene_number", idx))
            loc_s = loc_map.get(sn, {})
            merged_scenes.append(
                {
                    "scene_number": sn,
                    "era_label": loc_s.get("era_label") or orig.get("era_label", ""),
                    "narration": loc_s.get("narration") or orig["narration"],
                    "visual_prompt": orig["visual_prompt"],
                    "pixabay_query": orig.get("pixabay_query", "islamic architecture mosque"),
                    "ambient_sfx": orig.get("ambient_sfx", "wind"),
                }
            )

        merged_scenes = self._dedup_closing_scene(
            merged_scenes,
            ch["cta_short"] if spec.is_short else ch["cta_long"],
        )

        return {
            "language_code": lang_code,
            "channel_name": ch["channel_name"],
            "title": loc.get("title", master["topic_title"]),
            "hook_banner": loc.get("hook_banner", loc.get("title", master["topic_title"])[:45]),
            "description": loc.get("description", ""),
            "tags": loc.get("tags", []),
            "hashtags": loc.get("hashtags", ch["default_hashtags"]),
            "thumbnail_headline": loc.get("thumbnail_headline", master.get("thumbnail_headline", "")),
            "scenes": merged_scenes,
        }
