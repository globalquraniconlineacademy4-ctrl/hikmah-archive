"""Visual media fetcher: Cloudflare Flux-1-Schnell primary + smart quota fallback to Pixabay HD still photos + procedural plate."""

from __future__ import annotations

import hashlib
import io
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Set

import requests
from PIL import Image, ImageDraw, ImageStat

from engine.config import (
    BLOCKED_BROLL_TERMS,
    FORBIDDEN_VISUAL_TERMS,
    FORMAT_SPECS,
    THEME_GOLD_RGB,
    THEME_NAVY_RGB,
)
from engine.db import DatabaseManager


def sanitize_flux_prompt(raw_prompt: str) -> str:
    """Enforce Strictly Halal, Faceless, watermark-free, Dark Navy & Antique Gold visual style."""
    cleaned = raw_prompt or "Ancient Islamic geometric dome under starry night sky"
    for term in FORBIDDEN_VISUAL_TERMS + BLOCKED_BROLL_TERMS:
        cleaned = re.sub(rf"\b{re.escape(term)}s?\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(watermark|logo|text|signature|caption|label|brand)\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.")
    return (
        f"{cleaned}, strictly faceless, no humans, no people, no animals, no text, no watermark, "
        "no glitch, no color bars, no horizontal glitch, no scanlines, no neon, no backpack, "
        "no mountain hiking, no modern stairs, no pipe lamp, no lightbulb, no typewriter, "
        "no ship wheel, no nautical compass, no pagoda, no torii, no east asian gate, no lantern, "
        "no bamboo temple, no generic courtyard, "
        "cinematic minimalist documentary aesthetic, dark navy blue and antique golden lighting, "
        "ultra detailed architectural photography, 8k, dignified atmosphere"
    )


class MediaFetcher:
    """Fetches or generates Strictly Halal & Faceless visual frames for scenes and thumbnails."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.cf_account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
        self.cf_token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
        self.pixabay_key = os.getenv("PIXABAY_API_KEY", "").strip()
        self.flux_exhausted = False
        self._used_pixabay_ids = self.db.get_used_media_ids("pixabay")
        self._used_image_hashes: Set[str] = set()

    @staticmethod
    def _is_valid_image(img: Image.Image) -> bool:
        """Reject tiny, flat/corrupt, or horizontal color-bar / RGB glitch frames."""
        if min(img.size) < 480:
            return False
        stat = ImageStat.Stat(img)
        if sum(stat.stddev) / 3.0 < 8.0:
            return False
        # Sample on 64x64 thumbnail to detect neon/glitch saturation spikes and horizontal color-bars
        small = img.resize((64, 64), Image.Resampling.BILINEAR)
        hsv = small.convert("HSV")
        pixels = list(hsv.getdata())
        neon_count = sum(1 for _, s, v in pixels if s > 215 and v > 145)
        if neon_count / max(1, len(pixels)) > 0.30:
            return False
        # Detect horizontal glitch/color-bar bands: rows with flat hue/sat across width and sharp row-to-row hue jumps
        rgb_px = list(small.convert("RGB").getdata())
        glitch_rows = 0
        for y in range(64):
            row = rgb_px[y * 64 : (y + 1) * 64]
            row_hsv = pixels[y * 64 : (y + 1) * 64]
            high_sat = sum(1 for _, s, v in row_hsv if s > 200 and v > 120)
            if high_sat >= 48:
                # Check if row has strong artificial horizontal banding
                diffs = sum(
                    abs(row[x][0] - row[x - 1][0]) + abs(row[x][1] - row[x - 1][1]) + abs(row[x][2] - row[x - 1][2])
                    for x in range(1, 64)
                ) / 63.0
                if diffs < 12.0 or diffs > 110.0:
                    glitch_rows += 1
        if glitch_rows >= 10:
            return False
        return True

    def _save_verified_image(self, img: Image.Image, width: int, height: int, out_path: Path) -> bool:
        if not self._is_valid_image(img):
            return False
        fitted = self._fit_cover(img, width, height)
        buf = io.BytesIO()
        fitted.save(buf, "JPEG", quality=92)
        raw_bytes = buf.getvalue()
        img_hash = hashlib.sha256(raw_bytes).hexdigest()
        if img_hash in self._used_image_hashes:
            return False
        self._used_image_hashes.add(img_hash)
        out_path.write_bytes(raw_bytes)
        return True

    def _generate_flux_image(self, prompt: str, width: int, height: int, out_path: Path) -> bool:
        if self.flux_exhausted or not self.cf_account_id or not self.cf_token:
            return False

        # Flux-1-schnell supports standard dimensions; request 1024x1024 or aspect-friendly and resize/crop
        req_w, req_h = (768, 1344) if height > width else (1344, 768)
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.cf_account_id}/ai/run/@cf/black-forest-labs/flux-1-schnell"
        headers = {
            "Authorization": f"Bearer {self.cf_token}",
            "Content-Type": "application/json",
        }
        payload = {
            "prompt": sanitize_flux_prompt(prompt),
            "steps": 4,
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=60)
            if resp.status_code == 429:
                print("[Media] Cloudflare 429 quota reached — disabling Flux for rest of this run, switching to Pixabay.")
                self.flux_exhausted = True
                return False

            ctype = resp.headers.get("Content-Type", "")
            if "application/json" in ctype:
                data = resp.json()
                errors = data.get("errors") or []
                if any(e.get("code") == 4006 for e in errors) or not data.get("success", True):
                    if any(e.get("code") == 4006 for e in errors):
                        print("[Media] Cloudflare code 4006 (10,000 neurons exhausted) — switching to Pixabay.")
                        self.flux_exhausted = True
                    return False
                # Base64 image inside result.image
                b64_img = (data.get("result") or {}).get("image")
                if b64_img:
                    import base64

                    img = Image.open(io.BytesIO(base64.b64decode(b64_img))).convert("RGB")
                    if self._save_verified_image(img, width, height, out_path):
                        return True
                return False

            if resp.status_code == 200 and resp.content:
                img = Image.open(io.BytesIO(resp.content)).convert("RGB")
                if self._save_verified_image(img, width, height, out_path):
                    return True
        except Exception as exc:
            print(f"[Media] Flux request warning: {exc}")
        return False

    def _fetch_pixabay_photo(self, query: str, width: int, height: int, out_path: Path) -> bool:
        if not self.pixabay_key:
            return False

        orientation = "vertical" if height > width else "horizontal"
        clean_q = query or "islamic architecture"
        for term in FORBIDDEN_VISUAL_TERMS + BLOCKED_BROLL_TERMS:
            clean_q = re.sub(rf"\b{re.escape(term)}s?\b", "", clean_q, flags=re.IGNORECASE)
        clean_q = re.sub(r"\s+", " ", clean_q).strip() or "islamic architecture"
        safe_queries = [
            clean_q,
            f"{clean_q} historic",
            "islamic architecture mosque",
            "ancient arabic manuscript",
            "brass astrolabe antique",
        ]
        blocked_tags = set(FORBIDDEN_VISUAL_TERMS + BLOCKED_BROLL_TERMS) | {
            "watermark", "logo", "frame", "border", "magazine", "mockup", "banner", "text",
        }
        for q in safe_queries:
            try:
                resp = requests.get(
                    "https://pixabay.com/api/",
                    params={
                        "key": self.pixabay_key,
                        "q": q,
                        "image_type": "photo",
                        "orientation": orientation,
                        "safesearch": "true",
                        "per_page": 20,
                    },
                    timeout=25,
                )
                if resp.status_code != 200:
                    continue
                hits = resp.json().get("hits") or []
                for hit in hits:
                    mid = str(hit.get("id", ""))
                    tags = (hit.get("tags") or "").lower()
                    if not mid or mid in self._used_pixabay_ids:
                        continue
                    if any(bad in tags for bad in blocked_tags):
                        continue
                    img_url = hit.get("largeImageURL") or hit.get("fullHDURL") or hit.get("webformatURL")
                    if not img_url:
                        continue
                    img_resp = requests.get(img_url, timeout=30)
                    if img_resp.status_code == 200:
                        img = Image.open(io.BytesIO(img_resp.content)).convert("RGB")
                        if not self._save_verified_image(img, width, height, out_path):
                            continue
                        self._used_pixabay_ids.add(mid)
                        self.db.record_used_media_id("pixabay", mid, q)
                        return True
            except Exception as exc:
                print(f"[Media] Pixabay warning ({q}): {exc}")
        return False

    def _create_fallback_plate(self, width: int, height: int, seed_idx: int, out_path: Path) -> None:
        """Emergency Dark Navy & Antique Gold geometric Islamic star plate."""
        img = Image.new("RGB", (width, height), THEME_NAVY_RGB)
        draw = ImageDraw.Draw(img)

        # Subtle vertical navy gradient
        for y in range(0, height, 4):
            shade = int(10 + 18 * (y / height))
            draw.rectangle([0, y, width, y + 4], fill=(shade, shade + 7, min(65, shade + 30)))

        # Geometric antique gold concentric octagram/rings
        cx, cy = width // 2, height // 2
        base_r = min(width, height) // 3
        for ring in range(1, 4):
            r = base_r * ring // 3
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=THEME_GOLD_RGB, width=3)

        # Subtle corner border
        pad = 48
        draw.rectangle([pad, pad, width - pad, height - pad], outline=THEME_GOLD_RGB, width=2)
        img.save(out_path, "JPEG", quality=90)

    @staticmethod
    def _fit_cover(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
        src_w, src_h = img.size
        scale = max(target_w / src_w, target_h / src_h)
        new_w, new_h = int(round(src_w * scale)), int(round(src_h * scale))
        resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        left = (new_w - target_w) // 2
        top = (new_h - target_h) // 2
        return resized.crop((left, top, left + target_w, top + target_h))

    def fetch_scene_visuals(self, scenes: List[Dict], mode: str, work_dir: Path) -> Dict[int, Path]:
        """Fetch/generate unique visuals for each scene (shared across 7 languages for efficiency)."""
        spec = FORMAT_SPECS[mode]
        visuals_dir = work_dir / "visuals"
        visuals_dir.mkdir(parents=True, exist_ok=True)
        result: Dict[int, Path] = {}

        for idx, scene in enumerate(scenes, start=1):
            sn = int(scene.get("scene_number", idx))
            out_path = visuals_dir / f"scene_{sn:03d}.jpg"
            if out_path.exists():
                result[sn] = out_path
                continue

            ok = self._generate_flux_image(scene.get("visual_prompt", ""), spec.width, spec.height, out_path)
            if not ok:
                ok = self._fetch_pixabay_photo(
                    scene.get("pixabay_query", "islamic architecture"),
                    spec.width,
                    spec.height,
                    out_path,
                )
            if not ok:
                self._create_fallback_plate(spec.width, spec.height, sn, out_path)

            result[sn] = out_path
        return result
