"""1920x1080 thumbnail generator with Cloudflare Flux (16:9), dark navy vignette, and Pillow bold typography."""

from __future__ import annotations

from pathlib import Path
from typing import List

from PIL import Image, ImageDraw, ImageFont

from engine.config import (
    THEME_CREAM_RGB,
    THEME_GOLD_RGB,
    THEME_NAVY_RGB,
    WATERMARK_TEXT,
    resolve_font_for_language,
)
from engine.media_fetcher import MediaFetcher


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
        # CJK or single long token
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
        return lines[:3]

    lines = []
    cur = ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:3]


class ThumbnailGenerator:
    """Generates 1920x1080 Dark Navy & Antique Gold thumbnails localized per language."""

    def __init__(self, media_fetcher: MediaFetcher) -> None:
        self.media_fetcher = media_fetcher

    def generate_base_plate(self, prompt: str, out_path: Path) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        ok = self.media_fetcher._generate_flux_image(prompt, 1920, 1080, out_path)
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
        img = Image.open(base_plate).convert("RGBA")
        img = img.resize((1920, 1080), Image.Resampling.LANCZOS)

        # Dark Navy left-to-right & bottom gradient vignette
        overlay = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        for x in range(0, 1920, 8):
            alpha = int(215 * max(0.0, 1.0 - (x / 1450.0)))
            odraw.rectangle([x, 0, x + 8, 1080], fill=(THEME_NAVY_RGB[0], THEME_NAVY_RGB[1], THEME_NAVY_RGB[2], alpha))
        for y in range(600, 1080, 6):
            alpha = int(185 * ((y - 600) / 480.0))
            odraw.rectangle([0, y, 1920, y + 6], fill=(THEME_NAVY_RGB[0], THEME_NAVY_RGB[1], THEME_NAVY_RGB[2], alpha))

        img = Image.alpha_composite(img, overlay).convert("RGB")
        draw = ImageDraw.Draw(img)

        # Antique Gold framing accent bar
        draw.rectangle([72, 92, 86, 988], fill=THEME_GOLD_RGB)
        draw.rectangle([36, 36, 1884, 1044], outline=THEME_GOLD_RGB, width=3)

        font_info = resolve_font_for_language(lang_code, bold=True)
        badge_font = _load_font(font_info["path"], 38)
        title_font = _load_font(font_info["path"], 112 if lang_code not in ("ja", "ko") else 92)

        # Brand badge
        draw.text((120, 110), WATERMARK_TEXT.upper(), font=badge_font, fill=THEME_GOLD_RGB)

        # Headline with shadow
        lines = _wrap_text(draw, headline.strip(), title_font, max_width=1120)
        y_cursor = 340
        for idx, line in enumerate(lines):
            color = THEME_GOLD_RGB if idx == 0 else THEME_CREAM_RGB
            draw.text((124, y_cursor + 5), line, font=title_font, fill=(5, 8, 20))
            draw.text((120, y_cursor), line, font=title_font, fill=color)
            y_cursor += 138

        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, "JPEG", quality=93)
        return out_path
