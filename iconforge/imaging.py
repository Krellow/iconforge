"""Decode any candidate (PNG/JPG/WebP/ICO/SVG/GIF) into an RGBA Pillow image."""
from __future__ import annotations

import io

from PIL import Image, ImageOps

SVG_RENDER_SIZE = 1024


def is_svg(data: bytes, content_type: str = "") -> bool:
    if "svg" in content_type:
        return True
    head = data[:512].lstrip().lower()
    return head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:2048].lower())


def decode(data: bytes, content_type: str = "") -> Image.Image:
    if is_svg(data, content_type):
        return _decode_svg(data)
    img = Image.open(io.BytesIO(data))
    if img.format == "ICO":
        # ICO files hold several sizes; take the biggest.
        sizes = sorted(img.info.get("sizes", {img.size}), key=lambda s: s[0] * s[1])
        if sizes:
            img.size = sizes[-1]
    if getattr(img, "is_animated", False):
        img.seek(0)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGBA")


def _decode_svg(data: bytes) -> Image.Image:
    import resvg_py

    text = data.decode("utf-8", errors="replace")
    # Render the long side at SVG_RENDER_SIZE; resvg keeps the aspect ratio when only one side is set.
    png = resvg_py.svg_to_bytes(svg_string=text, width=SVG_RENDER_SIZE)
    img = Image.open(io.BytesIO(bytes(png))).convert("RGBA")
    if img.height > SVG_RENDER_SIZE * 1.5:  # very tall SVG: re-render by height instead
        png = resvg_py.svg_to_bytes(svg_string=text, height=SVG_RENDER_SIZE)
        img = Image.open(io.BytesIO(bytes(png))).convert("RGBA")
    return img


def to_png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
