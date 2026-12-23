"""1920x1080 thumbnail generator with Anti-Repetition Guard and YouTube/Facebook Safe-Zone typography."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from engine.config import (
    RECENT_THUMBNAILS_PATH,
    THEME_CREAM_RGB,
    THEME_GOLD_RGB,
    WATERMARK_TEXT,
    resolve_font_for_language,
)
from engine.media_fetcher import MediaFetcher


_THUMB_LOCK = threading.Lock()

# Subtle composition & mood variations to prevent repetitive-looking thumbnails
_STYLE_VARIANTS = [
    {"tint": (10, 17, 40), "contrast": 1.12, "mood": "deep twilight indigo glow"},
    {"tint": (14, 22, 52), "contrast": 1.16, "mood": "warm antique lantern amber"},
    {"tint": (8, 14, 34), "contrast": 1.14, "mood": "starlit courtyard silhouette"},
    {"tint": (16, 20, 44), "contrast": 1.10, "mood": "golden dawn architectural shadow"},
]

_FALLBACK_HOOK_PREFIXES = {
    "en": ["THE UNTOLD", "HIDDEN", "FORGOTTEN", "LOST"],
    "es": ["EL SECRETO:", "HISTORIA OCULTA:", "LEGADO PERDIDO:"],
    "pt": ["O SEGREDO:", "HISTÓRIA OCULTA:", "LEGADO PERDIDO:"],
    "fr": ["L'HISTOIRE CACHÉE:", "LE SECRET:", "HÉRITAGE OUBLIÉ:"],
    "de": ["DAS GEHEIMNIS:", "VERBORGENE GESCHICHTE:", "VERGESSENES ERBE:"],
    "ja": ["知られざる", "歴史の真実：", "失われた"],
    "ko": ["숨겨진", "잊혀진", "역사 속"],
}


def _load_font(font_path: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if font_path and Path(font_path).is_file():
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> List[str]:
    words = text.split()
    if len(words) <= 1:
        lines: List[str] = []
        buf = ""
        for ch in text:
            test = buf + ch
            if draw.textlength(test, font=font) <= max_width:
                buf = test
            else:
                if buf:
                    lines.append(buf)
                buf = ch
        if buf:
            lines.append(buf)
        return lines[:2]

    lines = []
    cur = ""
    for w in words[:4]:  # Crisp 2-4 word mobile-first punch
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:2]


def _fit_text_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font_path: str,
    base_size: int,
    max_width: int,
) -> tuple[List[str], ImageFont.FreeTypeFont | ImageFont.ImageFont, int]:
    """Ensure every wrapped line stays strictly inside the central Safe-Zone width."""
    size = base_size
    while size >= 56:
        font = _load_font(font_path, size)
        lines = _wrap_text(draw, text, font, max_width=max_width)
        if lines and all(draw.textlength(ln, font=font) <= max_width for ln in lines):
            return lines, font, size
        size -= 8
    font = _load_font(font_path, 56)
    return _wrap_text(draw, text, font, max_width=max_width), font, 56


class ThumbnailGenerator:
    """Generates 1920x1080 Dark Navy & Antique Gold thumbnails with Anti-Repetition & Safe-Zone."""

    def __init__(self, media_fetcher: MediaFetcher) -> None:
        self.media_fetcher = media_fetcher
        RECENT_THUMBNAILS_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not RECENT_THUMBNAILS_PATH.exists():
            self._write_history({"entries": []})

    def _read_history(self) -> Dict:
        try:
            data = json.loads(RECENT_THUMBNAILS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), list):
                return data
        except Exception:
            pass
        return {"entries": []}

    def _write_history(self, data: Dict) -> None:
        RECENT_THUMBNAILS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _active_recent_entries(self) -> List[Dict]:
        """Return entries from the last 10 days (capped to last 10 videos)."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=10)
        entries = self._read_history().get("entries", [])
        active: List[Dict] = []
        for e in entries:
            ts_str = e.get("ts", "")
            try:
                dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if dt >= cutoff:
                    active.append(e)
            except Exception:
                continue
        return active[-10:]

    @staticmethod
    def _compute_bg_hash(img_path: Path) -> str:
        """Perceptual 16x9 grayscale hash to detect identical/near-identical backgrounds."""
        thumb = Image.open(img_path).convert("L").resize((16, 9), Image.Resampling.BILINEAR)
        return hashlib.md5(thumb.tobytes()).hexdigest()

    def _dedup_headline(self, headline: str, lang_code: str) -> str:
        clean = " ".join((headline or "").split()).strip()
        if not clean:
            return clean
        with _THUMB_LOCK:
            active = self._active_recent_entries()
            used_texts = {
                h.strip().lower()
                for e in active
                for h in e.get("headlines", [])
                if isinstance(h, str)
            }
            if clean.lower() in used_texts:
                prefixes = _FALLBACK_HOOK_PREFIXES.get(lang_code, _FALLBACK_HOOK_PREFIXES["en"])
                for pref in prefixes:
                    candidate = f"{pref} {clean}".strip()
                    if candidate.lower() not in used_texts:
                        clean = candidate
                        break
            if active:
                active[-1].setdefault("headlines", []).append(clean)
                self._write_history({"entries": active})
        return clean

    def generate_base_plate(self, prompt: str, out_path: Path) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with _THUMB_LOCK:
            active = self._active_recent_entries()
            used_hashes = {e.get("bg_hash") for e in active if e.get("bg_hash")}
            used_prompts = {(e.get("prompt") or "").strip().lower() for e in active}

        mood_idx = len(active) % len(_STYLE_VARIANTS)
        mood = _STYLE_VARIANTS[mood_idx]["mood"]
        base_prompt = (prompt or "Ancient Islamic geometric dome under starry night sky").strip()
        if base_prompt.lower() in used_prompts:
            base_prompt = f"{base_prompt}, {mood}, distinct wide architectural angle"

        clean_prompt = (
            f"{base_prompt}, {mood}, single clear focal subject, clean uncluttered composition, "
            "dramatic dignified studio documentary lighting, high contrast, "
            "no logos, no watermarks, no magazine borders, no frames, no stock overlays, no text"
        )

        ok = self.media_fetcher._generate_flux_image(clean_prompt, 1920, 1080, out_path)
        if ok and self._compute_bg_hash(out_path) in used_hashes:
            ok = False  # Reject repeated background and fetch fresh stock/fallback

        if not ok:
            fallback_queries = [
                "islamic architecture dome",
                "historic mosque courtyard lantern",
                "ancient desert stars horizon",
                "antique brass astrolabe dark",
            ]
            for q in fallback_queries:
                if self.media_fetcher._fetch_pixabay_photo(q, 1920, 1080, out_path):
                    if self._compute_bg_hash(out_path) not in used_hashes:
                        ok = True
                        break

        if not ok:
            self.media_fetcher._create_fallback_plate(1920, 1080, len(active) + 1, out_path)

        bg_hash = self._compute_bg_hash(out_path)
        with _THUMB_LOCK:
            active = self._active_recent_entries()
            active.append(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "bg_hash": bg_hash,
                    "prompt": base_prompt,
                    "headlines": [],
                }
            )
            self._write_history({"entries": active[-10:]})
        return out_path

    def render_localized_thumbnail(
        self,
        base_plate: Path,
        headline: str,
        lang_code: str,
        out_path: Path,
    ) -> Path:
        safe_headline = self._dedup_headline(headline, lang_code)
        variant_idx = int(hashlib.md5(f"{safe_headline}:{lang_code}".encode("utf-8")).hexdigest(), 16) % len(_STYLE_VARIANTS)
        variant = _STYLE_VARIANTS[variant_idx]
        tint = variant["tint"]

        img = Image.open(base_plate).convert("RGB").resize((1920, 1080), Image.Resampling.LANCZOS)
        img = ImageEnhance.Contrast(img).enhance(variant["contrast"]).convert("RGBA")

        # Universal Safe-Zone: central ~62% width (x: 370..1550) so text is crisp on YT 16:9 AND FB square/vertical grids
        overlay = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        # Soft full-frame dark navy vignette + darker center safe-zone band for legibility
        odraw.rectangle([0, 0, 1920, 1080], fill=(tint[0], tint[1], tint[2], 115))
        odraw.rectangle([280, 210, 1640, 870], fill=(tint[0], tint[1], tint[2], 110))

        img = Image.alpha_composite(img, overlay).convert("RGB")
        draw = ImageDraw.Draw(img)

        # Gold framing accent rules strictly inside the Safe-Zone (x: 420..1500)
        draw.line([(460, 240), (1460, 240)], fill=THEME_GOLD_RGB, width=4)
        draw.line([(460, 840), (1460, 840)], fill=THEME_GOLD_RGB, width=4)

        font_info = resolve_font_for_language(lang_code, bold=True)
        badge_font = _load_font(font_info["path"], 34)
        base_title_size = 136 if lang_code not in ("ja", "ko") else 112

        # Safe-Zone text max width = 1140px (~59% of 1920px), centered at x = 960
        lines, title_font, actual_size = _fit_text_lines(
            draw,
            safe_headline,
            font_info["path"],
            base_title_size,
            max_width=1140,
        )

        # Centered brand badge inside safe-zone
        badge_text = WATERMARK_TEXT.upper()
        bw = draw.textlength(badge_text, font=badge_font)
        draw.text((960 - bw / 2 + 2, 272), badge_text, font=badge_font, fill=(5, 8, 20))
        draw.text((960 - bw / 2, 270), badge_text, font=badge_font, fill=THEME_GOLD_RGB)

        line_h = int(actual_size * 1.24)
        total_h = len(lines) * line_h
        y_cursor = max(350, (1080 - total_h) // 2 + 15)

        for idx, line in enumerate(lines):
            color = THEME_GOLD_RGB if idx == 0 else THEME_CREAM_RGB
            lw = draw.textlength(line, font=title_font)
            tx = 960 - lw / 2
            draw.text((tx + 5, y_cursor + 6), line, font=title_font, fill=(5, 8, 20))
            draw.text(
                (tx, y_cursor),
                line,
                font=title_font,
                fill=color,
                stroke_width=7,
                stroke_fill=(5, 8, 20),
            )
            y_cursor += line_h

        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, "JPEG", quality=94)
        return out_path
