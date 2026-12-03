"""Optional GPU features: AI background removal (rembg/BiRefNet) and AI upscaling (Real-ESRGAN via spandrel).

Both are lazy-loaded. If the extra packages aren't installed, the tool falls back to
non-AI methods (colour-key removal, Lanczos resize) and the UI says so.
"""
from __future__ import annotations

import hashlib
import threading
import urllib.request
from collections import OrderedDict
from functools import lru_cache

from PIL import Image

from .config import CACHE_DIR

UPSCALE_MODELS = {
    # Good on flat logos and line art.
    "RealESRGAN_x4plus_anime_6B": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
    # Better on photos / textured logos.
    "RealESRGAN_x4plus": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
}
DEFAULT_UPSCALE_MODEL = "RealESRGAN_x4plus_anime_6B"
REMBG_MODEL = "birefnet-general"

_lock = threading.Lock()
_rembg_session = None
_upscaler = None
_upscaler_name = None
_upscale_cache: OrderedDict[str, Image.Image] = OrderedDict()
_rembg_cache: OrderedDict[str, Image.Image] = OrderedDict()


def _ort_cuda_loads() -> bool:
    """Can onnxruntime really use CUDA? get_available_providers() lists CUDA whenever the GPU
    build is installed, even if its CUDA/cuDNN DLLs are missing, so try loading the provider."""
    try:
        import ctypes
        import os
        import sys

        import onnxruntime as ort
        if "CUDAExecutionProvider" not in ort.get_available_providers():
            return False
        try:
            import torch  # noqa: F401  (adds its bundled CUDA DLLs to the search path)
        except ImportError:
            pass
        lib = "onnxruntime_providers_cuda.dll" if sys.platform == "win32" else "libonnxruntime_providers_cuda.so"
        ctypes.CDLL(os.path.join(os.path.dirname(ort.__file__), "capi", lib))
        return True
    except Exception:
        return False


@lru_cache(maxsize=1)
def _static_status() -> dict:
    out = {"rembg": False, "rembg_gpu": False, "upscaler": False, "cuda": False, "device": "cpu"}
    try:
        import rembg  # noqa: F401
        out["rembg"] = True
        out["rembg_gpu"] = _ort_cuda_loads()
    except Exception:
        pass
    try:
        import spandrel  # noqa: F401
        import torch
        out["upscaler"] = True
        out["cuda"] = bool(torch.cuda.is_available())
        if out["cuda"]:
            out["device"] = torch.cuda.get_device_name(0)
    except Exception:
        pass
    return out


def status() -> dict:
    out = dict(_static_status())
    if _rembg_session is not None:  # once the model has loaded, report what it actually runs on
        out["rembg_gpu"] = _rembg_session.inner_session.get_providers()[0] != "CPUExecutionProvider"
    return out


# ---------- background removal ----------

def remove_background(img: Image.Image) -> Image.Image:
    global _rembg_session
    try:
        # onnxruntime-gpu doesn't ship the CUDA/cuDNN runtime. On Windows it only finds them
        # if torch (which bundles them in torch/lib) is imported first; otherwise it silently
        # falls back to CPU.
        import torch  # noqa: F401
    except ImportError:
        pass
    try:
        from rembg import new_session, remove
    except ImportError as e:
        raise RuntimeError("AI background removal needs the 'ai' extra. See README > GPU features.") from e
    # The editor re-renders on every slider change; only run the model once per image.
    key = hashlib.md5(img.tobytes()).hexdigest() + f"{img.size}{img.mode}"
    with _lock:
        out = _rembg_cache.get(key)
        if out is None:
            if _rembg_session is None:
                _rembg_session = new_session(REMBG_MODEL)
            out = remove(img, session=_rembg_session).convert("RGBA")
            _rembg_cache[key] = out
            while len(_rembg_cache) > 24:
                _rembg_cache.popitem(last=False)
        else:
            _rembg_cache.move_to_end(key)
    return out.copy()


# ---------- upscaling ----------

def _load_upscaler(name: str):
    global _upscaler, _upscaler_name
    if _upscaler is not None and _upscaler_name == name:
        return _upscaler
    import torch
    from spandrel import ImageModelDescriptor, ModelLoader

    url = UPSCALE_MODELS.get(name, UPSCALE_MODELS[DEFAULT_UPSCALE_MODEL])
    path = CACHE_DIR / "models" / url.rsplit("/", 1)[1]
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(url, path)
    model = ModelLoader().load_from_file(str(path))
    assert isinstance(model, ImageModelDescriptor)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device).eval()
    if device == "cuda":
        model.model.half() if model.supports_half else None
    _upscaler, _upscaler_name = model, name
    return model


def ai_upscale(img: Image.Image, model_name: str = DEFAULT_UPSCALE_MODEL) -> Image.Image:
    """4x upscale. Alpha is upscaled separately with Lanczos (models are RGB-only)."""
    import numpy as np
    import torch

    with _lock:
        model = _load_upscaler(model_name)
        device = next(model.model.parameters()).device
        half = next(model.model.parameters()).dtype == torch.float16
        rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
        t = torch.from_numpy(rgb).permute(2, 0, 1).unsqueeze(0).to(device)
        t = t.half() if half else t
        with torch.inference_mode():
            out = model(t).float().clamp(0, 1)
        arr = (out.squeeze(0).permute(1, 2, 0).cpu().numpy() * 255).round().astype("uint8")
    up = Image.fromarray(arr, "RGB").convert("RGBA")
    up.putalpha(img.getchannel("A").resize(up.size, Image.LANCZOS))
    return up


def upscale_to(img: Image.Image, target: tuple[int, int], mode: str, settings: dict,
               cache_key: str | None = None) -> Image.Image:
    """Resize logo to target. Uses AI when enlarging a lot and AI is available (mode auto/ai)."""
    enlarge = target[0] / img.width
    use_ai = mode == "ai" or (mode == "auto" and enlarge > 1.6 and status()["upscaler"])
    if use_ai:
        key = (cache_key or "") + hashlib.md5(img.tobytes()).hexdigest() + settings.get("upscale_model", "")
        big = _upscale_cache.get(key)
        if big is None:
            try:
                big = img
                # Run 4x passes until big enough (max 2 passes), capped at 2048px.
                for _ in range(2):
                    if big.width >= target[0] or big.width * 4 > 4096:
                        break
                    big = ai_upscale(big, settings.get("upscale_model") or DEFAULT_UPSCALE_MODEL)
            except Exception as e:
                if mode == "ai":
                    raise RuntimeError(f"AI upscaling unavailable: {e}. See README > GPU features.") from e
                big = img
            _upscale_cache[key] = big
            while len(_upscale_cache) > 24:
                _upscale_cache.popitem(last=False)
        img = big
    return img.resize(target, Image.LANCZOS)
