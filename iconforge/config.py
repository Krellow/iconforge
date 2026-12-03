"""Settings: repo paths, API keys and the default icon style.

Keys live in `config.local.json` (git-ignored) or environment variables, never in the repo.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICONS_DIR = ROOT / "icons"
LIBRARY_FILE = ROOT / "library.json"
CACHE_DIR = ROOT / ".cache"
LOCAL_CONFIG = ROOT / "config.local.json"

SIZES = (256,)

# The house style. Every field can be overridden per icon in the editor.
DEFAULT_STYLE: dict = {
    "bg": {
        "mode": "auto",          # auto | solid | gradient | transparent
        "color": "#1c1c1e",      # solid colour, and fallback for auto
        "color2": "#3a3a3c",     # gradient end
        "angle": 135,            # gradient angle in degrees
    },
    "radius": 22,                # corner radius, % of icon size (50 = circle)
    "padding": 16,               # space around the logo, % of icon size
    "offset_x": 0,               # nudge logo, % of icon size
    "offset_y": 0,
    "trim": True,                # crop empty/uniform borders from the source first
    "remove_bg": {
        "mode": "none",          # none | color | ai
        "tolerance": 24,         # 0-255, for colour mode
    },
    "upscale": "auto",           # auto | none | lanczos | ai
    "recolor": None,             # hex colour to tint a monochrome logo, or null
    "border": {"width": 0, "color": "#ffffff"},  # width in % of size
    "shadow": False,             # soft drop shadow under the logo
    "label": {
        "text": "",
        "color": "#ffffff",
        "size": 13,              # % of icon size
        "position": "bottom",    # bottom | top
        "bold": True,
        "band": False,           # draw a translucent band behind the text
    },
}


def merged_style(overrides: dict | None) -> dict:
    """Deep-merge user overrides onto the default style."""
    style = copy.deepcopy(DEFAULT_STYLE)

    def merge(dst: dict, src: dict) -> None:
        for k, v in (src or {}).items():
            if isinstance(v, dict) and isinstance(dst.get(k), dict):
                merge(dst[k], v)
            else:
                dst[k] = v

    merge(style, overrides or {})
    return style


def load_settings() -> dict:
    data: dict = {}
    if LOCAL_CONFIG.exists():
        try:
            data = json.loads(LOCAL_CONFIG.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
    return {
        "gemini_api_key": os.environ.get("GEMINI_API_KEY") or data.get("gemini_api_key", ""),
        "gemini_model": data.get("gemini_model", "gemini-flash-lite-latest"),
        "brave_api_key": os.environ.get("BRAVE_API_KEY") or data.get("brave_api_key", ""),
        "auto_push": bool(data.get("auto_push", False)),
        "font_path": data.get("font_path", ""),
        "github_repo": data.get("github_repo") or detect_github_repo(),
        "upscale_model": data.get("upscale_model", "RealESRGAN_x4plus_anime_6B"),
        "gemini_image_model": data.get("gemini_image_model", "gemini-3.1-flash-image"),
    }


def save_settings(patch: dict) -> dict:
    data = {}
    if LOCAL_CONFIG.exists():
        try:
            data = json.loads(LOCAL_CONFIG.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    data.update({k: v for k, v in patch.items() if v is not None})
    LOCAL_CONFIG.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return load_settings()


def detect_github_repo() -> str:
    """Return 'owner/repo' from the git remote, or '' if none."""
    try:
        url = subprocess.run(
            ["git", "-C", str(ROOT), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    if "github.com" not in url:
        return ""
    tail = url.split("github.com", 1)[1].lstrip(":/")
    return tail.removesuffix(".git")
