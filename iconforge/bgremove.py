"""AI background removal without PyTorch.

- "ai":     IS-Net (isnet-general-use, ~170 MB) run on the CPU with onnxruntime. Offline, no limits,
            keeps the logo's pixels; only the alpha channel is computed.
- "gemini": Gemini redraws the logo on pure green, which is then keyed out. Nothing to install,
            but uses the free-tier quota and may change small details.

Results are cached on disk by image content, so slider changes and restarts don't redo the work
(or spend Gemini quota).
"""
from __future__ import annotations

import base64
import hashlib
import io
import threading
import urllib.request

import httpx
from PIL import Image, ImageChops, ImageFilter

from .config import CACHE_DIR

MODEL_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"
MODEL_PATH = CACHE_DIR / "models" / "isnet-general-use.onnx"
RESULT_DIR = CACHE_DIR / "bg"
GEMINI_API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

_lock = threading.Lock()
_session = None


def available() -> bool:
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def remove(img: Image.Image, mode: str, settings: dict) -> Image.Image:
    """mode: 'ai' (local CPU model) or 'gemini'."""
    img = img.convert("RGBA")
    key = hashlib.sha1(img.tobytes() + repr(img.size).encode()).hexdigest()[:20]
    path = RESULT_DIR / f"{mode}-{key}.png"
    if path.exists():
        return Image.open(path).convert("RGBA")
    out = _local(img) if mode == "ai" else _gemini(img, settings)
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    out.save(path, "PNG")
    return out


# ---------- local model ----------

def _load():
    global _session
    if _session is None:
        try:
            import onnxruntime as ort
        except ImportError as e:
            raise RuntimeError("AI background removal needs onnxruntime: run `uv sync`.") from e
        if not MODEL_PATH.exists():
            MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = MODEL_PATH.with_suffix(".part")
            urllib.request.urlretrieve(MODEL_URL, tmp)  # ~170 MB, once
            tmp.replace(MODEL_PATH)
        _session = ort.InferenceSession(str(MODEL_PATH), providers=["CPUExecutionProvider"])
    return _session


def _local(img: Image.Image) -> Image.Image:
    import numpy as np

    with _lock:
        sess = _load()
        size = 1024  # IS-Net input
        x = np.asarray(img.convert("RGB").resize((size, size), Image.LANCZOS), dtype=np.float32)
        x = x / max(float(x.max()), 1e-6) - 0.5
        x = x.transpose(2, 0, 1)[None]
        pred = sess.run(None, {sess.get_inputs()[0].name: x})[0][0, 0]
    pred = (pred - pred.min()) / max(float(pred.max() - pred.min()), 1e-6)
    mask = Image.fromarray((pred * 255).astype("uint8"), "L").resize(img.size, Image.LANCZOS)
    out = img.copy()
    out.putalpha(ImageChops.multiply(img.getchannel("A"), mask))
    return out


# ---------- Gemini ----------

def _screen_for(img: Image.Image) -> str:
    """Green screen, unless the logo itself is mostly green: then magenta."""
    import numpy as np
    a = np.asarray(img.convert("RGBA"), dtype=np.int16)
    vis = a[a[..., 3] > 128][:, :3]
    if len(vis) == 0:
        return "green"
    greenish = (vis[:, 1] - np.maximum(vis[:, 0], vis[:, 2])) > 40
    return "magenta" if greenish.mean() > 0.15 else "green"


def _gemini(img: Image.Image, settings: dict) -> Image.Image:
    key = settings.get("gemini_api_key")
    if not key:
        raise RuntimeError("Gemini background removal needs a Gemini API key (Settings).")
    model = settings.get("gemini_image_model") or "gemini-2.5-flash-image"
    screen = _screen_for(img)
    hex_ = "#00FF00" if screen == "green" else "#FF00FF"
    buf = io.BytesIO()
    flat = Image.new("RGB", img.size, (255, 255, 255))
    flat.paste(img, mask=img.getchannel("A"))
    flat.save(buf, "PNG")
    prompt = (f"Reproduce this exact logo, unchanged in shape, colours and proportions, centred on a "
              f"perfectly flat pure {screen} ({hex_}) background. Remove everything that is background. "
              "No shadows, no gradients, no border, no text added, square image.")
    body = {
        "contents": [{"parts": [
            {"text": prompt},
            {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(buf.getvalue()).decode()}},
        ]}],
        "generationConfig": {"responseModalities": ["IMAGE"]},
    }
    try:
        r = httpx.post(GEMINI_API.format(model=model), params={"key": key}, json=body, timeout=90)
    except httpx.HTTPError as e:
        raise RuntimeError(f"Gemini request failed: {e}") from e
    if r.status_code == 429:
        if "limit: 0" in r.text:
            raise RuntimeError("Your Gemini key has no free image quota (Google's free tier allows 0 image "
                               "requests); it needs billing enabled. Use 'AI (local, CPU)' instead.")
        raise RuntimeError("Gemini quota reached. Try again later, or use 'AI (local, CPU)'.")
    if r.status_code >= 400:
        raise RuntimeError(f"Gemini error {r.status_code}: {r.text[:200]}")
    for part in r.json()["candidates"][0]["content"].get("parts", []):
        inline = part.get("inlineData") or part.get("inline_data")
        if inline:
            return key_out(Image.open(io.BytesIO(base64.b64decode(inline["data"]))), screen)
    raise RuntimeError("Gemini returned no image (the model may not support image editing on your plan).")


def key_out(img: Image.Image, screen: str = "green") -> Image.Image:
    """Make the green (or magenta) screen transparent and remove colour spill on the edges."""
    import numpy as np
    a = np.asarray(img.convert("RGB"), dtype=np.float32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    if screen == "green":
        excess = g - np.maximum(r, b)          # how much greener than the other channels
    else:
        excess = np.minimum(r, b) - g          # how much more magenta
    alpha = np.clip((140 - excess) / 80, 0, 1)  # >140: background, <60: logo, ramp between
    edge = alpha < 1
    if screen == "green":
        g = np.where(edge, np.minimum(g, np.maximum(r, b)), g)
    else:
        cap = g + np.maximum(0, excess)
        r = np.where(edge, np.minimum(r, cap), r)
        b = np.where(edge, np.minimum(b, cap), b)
    out = np.dstack([r, g, b, alpha * 255]).round().clip(0, 255).astype("uint8")
    res = Image.fromarray(out, "RGBA")
    res.putalpha(res.getchannel("A").filter(ImageFilter.GaussianBlur(0.6)))
    return res
