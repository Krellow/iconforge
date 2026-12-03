"""Turn a source image + style into finished square icons.

Everything is drawn on a 1024px master canvas,
then downscaled to the output size (256px).
"""
from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat

from . import ai, bgremove
from .config import SIZES, merged_style

MASTER = 1024


# ---------- colour helpers ----------

def hex_to_rgb(value: str) -> tuple[int, int, int]:
    v = (value or "#000000").lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb[:3]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def edge_info(img: Image.Image) -> tuple[tuple[int, int, int], bool]:
    """Median colour of the 1px border, and whether that border is opaque."""
    w, h = img.size
    px = img.load()
    samples = []
    step = max(1, (w + h) // 200)
    for x in range(0, w, step):
        samples += [px[x, 0], px[x, h - 1]]
    for y in range(0, h, step):
        samples += [px[0, y], px[w - 1, y]]
    opaque = sum(1 for s in samples if s[3] > 240) / len(samples) > 0.9
    channels = list(zip(*samples))
    median = tuple(sorted(c)[len(c) // 2] for c in channels[:3])
    return median, opaque  # type: ignore[return-value]


# ---------- source clean-up ----------

def remove_bg_color(img: Image.Image, tolerance: int) -> Image.Image:
    """Make the background transparent by flood-filling from the borders."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    sentinel = (255, 0, 254)
    seeds = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
             (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
    for seed in seeds:
        if rgb.getpixel(seed) != sentinel:
            ImageDraw.floodfill(rgb, seed, sentinel, thresh=tolerance)
    r, g, b = rgb.split()
    is_bg = ImageChops.multiply(
        ImageChops.multiply(r.point(lambda v: 255 if v == 255 else 0),
                            g.point(lambda v: 255 if v == 0 else 0)),
        b.point(lambda v: 255 if v == 254 else 0),
    )
    # Soften the cut edge a little so it doesn't look jagged.
    keep = ImageChops.invert(is_bg).filter(ImageFilter.GaussianBlur(0.8))
    out = img.copy()
    out.putalpha(ImageChops.multiply(img.getchannel("A"), keep))
    return out


def trim(img: Image.Image, edge_rgb: tuple[int, int, int], opaque: bool) -> Image.Image:
    if opaque:
        bg = Image.new("RGB", img.size, edge_rgb)
        diff = ImageChops.difference(img.convert("RGB"), bg).convert("L").point(lambda v: 255 if v > 18 else 0)
        box = diff.getbbox()
    else:
        box = img.getchannel("A").point(lambda v: 255 if v > 10 else 0).getbbox()
    if not box:
        return img
    # Keep a hair of margin so anti-aliased edges survive.
    pad = max(1, int(max(img.size) * 0.004))
    x0, y0, x1, y1 = box
    return img.crop((max(0, x0 - pad), max(0, y0 - pad), min(img.width, x1 + pad), min(img.height, y1 + pad)))


def recolor(img: Image.Image, color: str) -> Image.Image:
    solid = Image.new("RGBA", img.size, hex_to_rgb(color) + (255,))
    solid.putalpha(img.getchannel("A"))
    return solid


# ---------- drawing helpers ----------

def rounded_mask(size: int, radius_pct: float, inset: int = 0) -> Image.Image:
    scale = 2  # supersample for smooth corners
    s = size * scale
    mask = Image.new("L", (s, s), 0)
    r = int(s * min(max(radius_pct, 0), 50) / 100)
    i = inset * scale
    ImageDraw.Draw(mask).rounded_rectangle((i, i, s - 1 - i, s - 1 - i), radius=max(0, r - i), fill=255)
    return mask.resize((size, size), Image.LANCZOS)


def gradient(size: int, c1: str, c2: str, angle: float) -> Image.Image:
    a, b = hex_to_rgb(c1), hex_to_rgb(c2)
    small = 256
    grad = Image.new("RGB", (small, small))
    px = grad.load()
    rad = math.radians(angle)
    dx, dy = math.cos(rad), math.sin(rad)
    norm = abs(dx) + abs(dy)
    for y in range(small):
        for x in range(small):
            t = ((x / small - 0.5) * dx + (y / small - 0.5) * dy) / norm + 0.5
            t = min(1, max(0, t))
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return grad.resize((size, size), Image.BICUBIC).convert("RGBA")


FONT_CANDIDATES = [
    r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
]


@lru_cache(maxsize=64)
def load_font(size: int, bold: bool, custom: str = "") -> ImageFont.ImageFont:
    paths = [custom] if custom else []
    paths += [p for p in FONT_CANDIDATES if bold or "b." not in Path(p).name.lower()]
    paths += FONT_CANDIDATES
    for p in paths:
        if p and os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


# ---------- main pipeline ----------

def prepare_source(src: Image.Image, style: dict, settings: dict | None = None) -> tuple[Image.Image, dict]:
    """Background removal, trim, recolour. Returns the cleaned logo and facts about the original."""
    edge_rgb, opaque = edge_info(src)
    facts = {"edge_rgb": edge_rgb, "opaque": opaque}
    img = src
    mode = style["remove_bg"]["mode"]
    if mode == "color":
        img = remove_bg_color(img, int(style["remove_bg"]["tolerance"]))
    elif mode in ("ai", "gemini"):
        img = bgremove.remove(img, mode, settings or {})
    removed = mode != "none"
    if style.get("trim", True):
        img = trim(img, edge_rgb, opaque and not removed)
    if style.get("recolor"):
        img = recolor(img, style["recolor"])
    facts["bg_removed"] = removed
    return img, facts


def pick_background(style: dict, logo: Image.Image, facts: dict) -> tuple[str, str]:
    """Resolve 'auto' to a concrete (mode, colour)."""
    bg = style["bg"]
    if bg["mode"] != "auto":
        return bg["mode"], bg["color"]
    if facts["opaque"] and not facts["bg_removed"]:
        # Logo has its own background: extend it so the logo sits seamlessly.
        return "solid", "#%02x%02x%02x" % facts["edge_rgb"]
    # Transparent logo: use the house colour, flipping to light if the logo itself is dark.
    stat = ImageStat.Stat(logo.convert("RGB"), mask=logo.getchannel("A").point(lambda v: 255 if v > 128 else 0))
    logo_lum = luminance(tuple(int(m) for m in stat.mean)) if stat.count[0] else 128
    house = bg["color"]
    if logo_lum < 70 and luminance(hex_to_rgb(house)) < 90:
        return "solid", "#f2f2f7"
    return "solid", house


def render_master(src: Image.Image, style_overrides: dict | None, settings: dict | None = None,
                  source_key: str | None = None) -> Image.Image:
    style = merged_style(style_overrides)
    settings = settings or {}
    logo, facts = prepare_source(src, style, settings)

    size = MASTER
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    # Background
    bg_mode, bg_color = pick_background(style, logo, facts)
    if bg_mode == "solid":
        canvas.paste(Image.new("RGBA", (size, size), hex_to_rgb(bg_color) + (255,)))
    elif bg_mode == "gradient":
        canvas = gradient(size, style["bg"]["color"], style["bg"]["color2"], style["bg"]["angle"])

    # Label reserves space at the top or bottom.
    label = style["label"]
    label_text = (label.get("text") or "").strip()
    label_h = int(size * label["size"] / 100 * 1.35) if label_text else 0

    pad = int(size * style["padding"] / 100)
    box_w = max(8, size - 2 * pad)
    box_h = max(8, size - 2 * pad - label_h)

    # Fit logo into box (upscaling smartly if the source is small).
    scale = min(box_w / logo.width, box_h / logo.height)
    target = (max(1, round(logo.width * scale)), max(1, round(logo.height * scale)))
    logo = ai.upscale_to(logo, target, style.get("upscale", "auto"), settings, cache_key=source_key)

    x = (size - target[0]) // 2 + int(size * style["offset_x"] / 100)
    top = pad + (label_h if label_text and label["position"] == "top" else 0)
    y = top + (box_h - target[1]) // 2 + int(size * style["offset_y"] / 100)

    if style.get("shadow"):
        shadow = Image.new("RGBA", logo.size, (0, 0, 0, 0))
        shadow.putalpha(logo.getchannel("A").point(lambda v: int(v * 0.45)))
        blur = int(size * 0.02)
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        layer.paste(shadow, (x, y + int(size * 0.015)), shadow)
        canvas = Image.alpha_composite(canvas, layer.filter(ImageFilter.GaussianBlur(blur)))

    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    layer.paste(logo, (x, y), logo)
    canvas = Image.alpha_composite(canvas, layer)

    if label_text:
        canvas = draw_label(canvas, label_text, label, pad, label_h, settings.get("font_path", ""))

    # Clip to rounded square (only when there is a background to clip).
    if bg_mode != "transparent":
        mask = rounded_mask(size, style["radius"])
        canvas.putalpha(ImageChops.multiply(canvas.getchannel("A"), mask))
        bw = int(size * style["border"]["width"] / 100)
        if bw > 0:
            outer = rounded_mask(size, style["radius"])
            inner = rounded_mask(size, style["radius"], inset=bw)
            ring = ImageChops.subtract(outer, inner)
            border = Image.new("RGBA", (size, size), hex_to_rgb(style["border"]["color"]) + (255,))
            border.putalpha(ring)
            canvas = Image.alpha_composite(canvas, border)
    return canvas


def draw_label(canvas: Image.Image, text: str, label: dict, pad: int, label_h: int, font_path: str) -> Image.Image:
    size = canvas.width
    draw_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(draw_layer)
    font_px = int(size * label["size"] / 100)
    max_w = size - 2 * max(pad // 2, int(size * 0.06))
    font = load_font(font_px, bool(label.get("bold", True)), font_path)
    while font_px > 10 and d.textlength(text, font=font) > max_w:
        font_px -= 4
        font = load_font(font_px, bool(label.get("bold", True)), font_path)
    if label["position"] == "top":
        band_y0 = int(pad * 0.5)
    else:
        band_y0 = size - int(pad * 0.5) - label_h
    if label.get("band"):
        d.rectangle((0, band_y0 - int(label_h * 0.1), size, band_y0 + label_h * 1.1), fill=(0, 0, 0, 110))
    cy = band_y0 + label_h // 2
    d.text((size // 2, cy), text, font=font, fill=hex_to_rgb(label["color"]) + (255,), anchor="mm")
    return Image.alpha_composite(canvas, draw_layer)


def render_sizes(master: Image.Image, sizes=SIZES) -> dict[int, Image.Image]:
    return {s: master.resize((s, s), Image.LANCZOS) for s in sizes}
