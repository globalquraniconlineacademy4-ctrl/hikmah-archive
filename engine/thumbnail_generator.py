"""1920x1080 thumbnail generator with Cloudflare Flux (16:9), varied composition, and crisp mobile-readable typography."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import List

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from engine.config import (
    THEME_CREAM_RGB,
    THEME_GOLD_RGB,
    THEME_NAVY_RGB,
    WATERMARK_TEXT,
    resolve_font_for_language,
)
from engine.media_fetcher import MediaFetcher


# Subtle composition & mood variations to prevent repetitive-looking thumbnails
_STYLE_VARIANTS = [
    {"text_side": "left", "tint": (10, 17, 40), "contrast": 1.12},
    {"text_side": "left", "tint": (14, 22, 52), "contrast": 1.16},
    {"text_side": "right", "tint": (8, 14, 34), "contrast": 1.14},
    {"text_side": "left", "tint": (16, 20, 44), "contrast": 1.10},
]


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
    for w in words[:4]:  # Enforce crisp 2-4 word mobile-first punch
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


class ThumbnailGenerator:
    """Generates 1920x1080 Dark Navy & Antique Gold thumbnails localized per language."""

    def __init__(self, media_fetcher: MediaFetcher) -> None:
        self.media_fetcher = media_fetcher

    def generate_base_plate(self, prompt: str, out_path: Path) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        clean_prompt = (
            f"{prompt}, single clear focal subject, clean uncluttered composition, "
            "dramatic dignified studio documentary lighting, high contrast"
        )
        ok = self.media_fetcher._generate_flux_image(clean_prompt, 1920, 1080, out_path)
        if not ok:
            ok = self.media_fetcher._fetch_pixabay_photo("islamic architecture dome", 1920, 1080, out_path)
        if not ok:
            self.media_fetcher._create_fallback_plate(1920, 1080, 1, out_path)
        return out_path

    def render_localized_thumbnail(
        self,
        base_plate: Path,
        headline: str,
        lang_code: str,
        out_path: Path,
    ) -> Path:
        variant_idx = int(hashlib.md5(f"{headline}:{lang_code}".encode("utf-8")).hexdigest(), 16) % len(_STYLE_VARIANTS)
        variant = _STYLE_VARIANTS[variant_idx]
        tint = variant["tint"]
        on_right = variant["text_side"] == "right"

        img = Image.open(base_plate).convert("RGB").resize((1920, 1080), Image.Resampling.LANCZOS)
        img = ImageEnhance.Contrast(img).enhance(variant["contrast"]).convert("RGBA")

        # Directional Dark Navy gradient vignette for crisp mobile readability without clutter
        overlay = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        for x in range(0, 1920, 8):
            ratio = (x / 1500.0) if on_right else (1.0 - x / 1500.0)
            alpha = int(225 * max(0.0, min(1.0, ratio)))
            odraw.rectangle([x, 0, x + 8, 1080], fill=(tint[0], tint[1], tint[2], alpha))
        for y in range(660, 1080, 6):
            alpha = int(175 * ((y - 660) / 420.0))
            odraw.rectangle([0, y, 1920, y + 6], fill=(tint[0], tint[1], tint[2], alpha))

        img = Image.alpha_composite(img, overlay).convert("RGB")
        draw = ImageDraw.Draw(img)

        font_info = resolve_font_for_language(lang_code, bold=True)
        badge_font = _load_font(font_info["path"], 36)
        title_size = 142 if lang_code not in ("ja", "ko") else 116
        title_font = _load_font(font_info["path"], title_size)

        lines = _wrap_text(draw, headline.strip(), title_font, max_width=1040)
        line_h = int(title_size * 1.22)
        total_h = len(lines) * line_h
        y_cursor = max(280, (1080 - total_h) // 2 + 20)

        if on_right:
            draw.rectangle([1834, 92, 1848, 988], fill=THEME_GOLD_RGB)
            badge_w = draw.textlength(WATERMARK_TEXT.upper(), font=badge_font)
            draw.text((1796 - badge_w, 108), WATERMARK_TEXT.upper(), font=badge_font, fill=THEME_GOLD_RGB)
            for idx, line in enumerate(lines):
                color = THEME_GOLD_RGB if idx == 0 else THEME_CREAM_RGB
                lw = draw.textlength(line, font=title_font)
                tx = 1796 - lw
                draw.text((tx + 5, y_cursor + 6), line, font=title_font, fill=(5, 8, 20))
                draw.text(
                    (tx, y_cursor),
                    line,
                    font=title_font,
                    fill=color,
                    stroke_width=6,
                    stroke_fill=(5, 8, 20),
                )
                y_cursor += line_h
        else:
            draw.rectangle([72, 92, 86, 988], fill=THEME_GOLD_RGB)
            draw.text((124, 108), WATERMARK_TEXT.upper(), font=badge_font, fill=THEME_GOLD_RGB)
            for idx, line in enumerate(lines):
                color = THEME_GOLD_RGB if idx == 0 else THEME_CREAM_RGB
                draw.text((129, y_cursor + 6), line, font=title_font, fill=(5, 8, 20))
                draw.text(
                    (124, y_cursor),
                    line,
                    font=title_font,
                    fill=color,
                    stroke_width=6,
                    stroke_fill=(5, 8, 20),
                )
                y_cursor += line_h

        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, "JPEG", quality=94)
        return out_path
