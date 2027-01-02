"""Central configuration, brand constants, channel loading, and cross-platform font resolution."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

CONFIG_PATH = BASE_DIR / "config" / "channels.json"
LOCAL_DB_PATH = BASE_DIR / "data" / "local_db.json"
RECENT_THUMBNAILS_PATH = BASE_DIR / "data" / "recent_thumbnails.json"
SFX_DIR = BASE_DIR / "sfx"
FONTS_DIR = BASE_DIR / "fonts"
TEMP_DIR = BASE_DIR / "temp"
OUTPUT_DIR = BASE_DIR / "output"

BRAND_NAME = "Hikmah Archive"
WATERMARK_TEXT = "Hikmah Archive"
ENABLE_YOUTUBE_AUTO_COMMENT = False

# Dignified Dark Navy Blue & Antique Golden Theme
THEME_NAVY_HEX = "#0A1128"
THEME_NAVY_RGB = (10, 17, 40)
THEME_GOLD_HEX = "#D4AF37"
THEME_GOLD_RGB = (212, 175, 55)
THEME_CREAM_HEX = "#F8F6F0"
THEME_CREAM_RGB = (248, 246, 240)

# Strictly Halal & Faceless Visual Directives
HALAL_NICHE_CATEGORIES = [
    "Islamic Golden Age",
    "Islamic History",
    "Muslim Scientists & Inventions",
    "Forgotten Civilizations",
    "Historic Architecture",
    "Life Wisdom",
]

FORBIDDEN_VISUAL_TERMS = [
    "person", "people", "human", "man", "woman", "child", "boy", "girl",
    "face", "portrait", "selfie", "crowd", "silhouette of a person", "warrior",
    "soldier", "scholar sitting", "king", "queen", "animal", "horse", "camel",
    "bird", "lion", "cat", "dog", "creature", "statue", "idol", "music",
    "instrument", "guitar", "oud", "violin", "drum", "flute", "alcohol", "wine",
]

BLOCKED_BROLL_TERMS = [
    "backpack", "hiking", "hiker", "trekker", "climber", "mountain", "summit", "camping", "tent",
    "stair", "stairs", "staircase", "escalator", "elevator", "skyscraper", "modern office",
    "pipe lamp", "edison bulb", "industrial lamp", "desk lamp", "lightbulb", "neon sign",
    "typewriter", "keyboard", "computer", "laptop", "smartphone",
    "ship wheel", "helm", "steering wheel", "nautical compass", "ship steering", "anchor", "pirate ship",
    "japanese", "japan", "torii", "shinto", "shrine", "pagoda", "temple bell", "asian bell",
    "gong", "buddha", "east asian", "east asian gate", "korean temple", "chinese temple",
    "courtyard", "lantern", "bamboo temple", "bamboo", "zen garden",
    "glitch", "corrupt", "neon", "cyberpunk", "rgb", "static", "distortion", "pixelated", "rainbow",
    "color bar", "colorbar", "scanline", "vhs", "tv static", "test pattern", "horizontal glitch", "chromatic aberration",
]


# Country-Native Fixed Publish Schedule (IANA Timezones -> Auto-DST, all within 08:00-22:00 local)
# Order per day: Short #1 (morning) -> Short #2 (afternoon) -> Long (evening / 3rd slot)
NATIVE_PUBLISH_SLOTS: Dict[str, Dict[str, object]] = {
    "ja": {"tz": "Asia/Tokyo", "short_1": (10, 0), "short_2": (15, 0), "long": (20, 0)},
    "ko": {"tz": "Asia/Seoul", "short_1": (10, 30), "short_2": (15, 30), "long": (20, 30)},
    "de": {"tz": "Europe/Berlin", "short_1": (9, 0), "short_2": (14, 0), "long": (19, 30)},
    "fr": {"tz": "Europe/Paris", "short_1": (9, 30), "short_2": (14, 30), "long": (20, 0)},
    "pt": {"tz": "America/Sao_Paulo", "short_1": (8, 30), "short_2": (13, 30), "long": (19, 30)},
    "es": {"tz": "America/Mexico_City", "short_1": (8, 30), "short_2": (13, 30), "long": (19, 0)},
    "en": {"tz": "America/New_York", "short_1": (9, 0), "short_2": (14, 0), "long": (19, 30)},
}


@dataclass(frozen=True)
class FormatSpec:
    mode: str
    width: int
    height: int
    fps: int
    min_duration_sec: int
    max_duration_sec: int
    target_duration_sec: int
    min_words: int
    max_words: int
    min_scenes: int
    max_scenes: int
    is_short: bool
    safety_buffer_hours: int


FORMAT_SPECS: Dict[str, FormatSpec] = {
    "short": FormatSpec(
        mode="short",
        width=1080,
        height=1920,
        fps=60,
        min_duration_sec=40,
        max_duration_sec=80,
        target_duration_sec=55,
        min_words=95,
        max_words=115,
        min_scenes=10,
        max_scenes=12,
        is_short=True,
        safety_buffer_hours=4,
    ),
    "medium": FormatSpec(
        mode="medium",
        width=1920,
        height=1080,
        fps=30,
        min_duration_sec=480,
        max_duration_sec=720,
        target_duration_sec=600,
        min_words=1200,
        max_words=1800,
        min_scenes=36,
        max_scenes=48,
        is_short=False,
        safety_buffer_hours=6,
    ),
    "deep_dive": FormatSpec(
        mode="deep_dive",
        width=1920,
        height=1080,
        fps=30,
        min_duration_sec=1800,
        max_duration_sec=2400,
        target_duration_sec=2040,
        min_words=4500,
        max_words=6000,
        min_scenes=90,
        max_scenes=120,
        is_short=False,
        safety_buffer_hours=6,
    ),
}


def load_channels_config() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def get_channels(region: str = "all") -> Dict[str, dict]:
    data = load_channels_config()["channels"]
    if region == "all":
        return data
    return {k: v for k, v in data.items() if v.get("region") == region}


def _fc_match(pattern: str) -> Optional[str]:
    if not shutil.which("fc-match"):
        return None
    try:
        out = subprocess.check_output(
            ["fc-match", "-f", "%{file}", pattern],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        if out and Path(out).is_file():
            return out
    except Exception:
        pass
    return None


def resolve_font_for_language(lang_code: str, bold: bool = True) -> Tuple_FontInfo:
    """Resolve a TTF/OTF/TTC font path and FFmpeg font family name for Linux and Windows."""
    is_windows = platform.system().lower() == "windows"
    lang = (lang_code or "en").lower()

    if lang in ("ja", "ko"):
        if lang == "ja":
            fc_patterns = ["Noto Sans CJK JP:bold", "Noto Sans CJK JP", "IPAGothic"]
            win_candidates = [
                r"C:\Windows\Fonts\YuGothB.ttc",
                r"C:\Windows\Fonts\meiryob.ttc",
                r"C:\Windows\Fonts\msgothic.ttc",
            ]
            linux_candidates = [
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
                "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
                "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            ]
            family_name = "Noto Sans CJK JP" if not is_windows else "Yu Gothic"
        else:
            fc_patterns = ["Noto Sans CJK KR:bold", "Noto Sans CJK KR", "NanumGothicBold"]
            win_candidates = [
                r"C:\Windows\Fonts\malgunbd.ttf",
                r"C:\Windows\Fonts\malgun.ttf",
            ]
            linux_candidates = [
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
                "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
                "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            ]
            family_name = "Noto Sans CJK KR" if not is_windows else "Malgun Gothic"
    else:
        fc_patterns = ["Montserrat:black", "Montserrat:bold", "DejaVu Sans:bold"]
        win_candidates = [
            str(FONTS_DIR / "Montserrat-ExtraBold.ttf"),
            str(FONTS_DIR / "Montserrat-Bold.ttf"),
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
        ]
        linux_candidates = [
            str(FONTS_DIR / "Montserrat-ExtraBold.ttf"),
            str(FONTS_DIR / "Montserrat-Bold.ttf"),
            "/usr/share/fonts/truetype/montserrat/Montserrat-Black.ttf",
            "/usr/share/fonts/truetype/montserrat/Montserrat-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        family_name = "Montserrat"

    # 1. Check bundled fonts directory first
    if FONTS_DIR.exists():
        for p in sorted(FONTS_DIR.glob("*")):
            if p.suffix.lower() in (".ttf", ".otf", ".ttc"):
                if lang not in ("ja", "ko") and "montserrat" in p.name.lower():
                    return {"path": str(p), "family": family_name}

    # 2. Check OS-specific direct paths
    candidates = win_candidates if is_windows else linux_candidates
    for c in candidates:
        if Path(c).is_file():
            return {"path": c, "family": family_name}

    # 3. Linux fc-match fallback
    if not is_windows:
        for pat in fc_patterns:
            matched = _fc_match(pat)
            if matched:
                return {"path": matched, "family": family_name}

    # 4. Final safe fallback
    return {"path": "", "family": "Sans"}


Tuple_FontInfo = Dict[str, str]


def ensure_runtime_dirs() -> None:
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (BASE_DIR / "data").mkdir(parents=True, exist_ok=True)


def get_env_list(prefix: str) -> List[str]:
    val = os.getenv(prefix, "")
    return [x.strip() for x in val.split(",") if x.strip()]
