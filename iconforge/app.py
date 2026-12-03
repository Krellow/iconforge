"""Local web app: FastAPI backend + single-page UI in ./static."""
from __future__ import annotations

import asyncio
import hashlib
import io
from functools import lru_cache
from pathlib import Path

import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from . import ai, library
from .config import DEFAULT_STYLE, ICONS_DIR, load_settings, merged_style, save_settings
from .imaging import decode, to_png_bytes
from .render import render_master, render_sizes
from .search import CAND_DIR, UA, cand_path, parse_bulk
from .search import search as run_search

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="IconForge")


# ---------- sources ----------

def source_path(source_id: str) -> Path:
    if source_id.startswith("lib-"):
        return ICONS_DIR / "source" / f"{source_id[4:]}.png"
    if not source_id.replace("-", "").isalnum():
        raise HTTPException(400, "bad source id")
    return cand_path(source_id)


@lru_cache(maxsize=32)
def _load_source(path: str, mtime: float) -> Image.Image:
    return Image.open(path).convert("RGBA")


def load_source(source_id: str) -> Image.Image:
    p = source_path(source_id)
    if not p.exists():
        raise HTTPException(404, "source not found (search again)")
    return _load_source(str(p), p.stat().st_mtime)


def store_source(data: bytes, content_type: str = "", origin: str = "upload") -> dict:
    img = decode(data, content_type)
    png = to_png_bytes(img)
    sid = "u" + hashlib.sha1(png).hexdigest()[:15]
    CAND_DIR.mkdir(parents=True, exist_ok=True)
    cand_path(sid).write_bytes(png)
    return {"id": sid, "source": origin, "tier": "manual", "label": origin, "width": img.width,
            "height": img.height, "url": "", "vector": False, "score": 1, "extra": {}}


# ---------- models ----------

class ParseReq(BaseModel):
    text: str


class SearchReq(BaseModel):
    name: str = ""
    url: str = ""
    web: bool = True


class UrlReq(BaseModel):
    url: str


class GenReq(BaseModel):
    name: str
    prompt: str = ""


class PreviewReq(BaseModel):
    source_id: str
    style: dict = {}
    size: int = 512


class SaveReq(BaseModel):
    source_id: str
    name: str
    url: str = ""
    tags: list[str] = []
    style: dict = {}
    slug: str | None = None
    overwrite: bool = False
    origin: str = ""


class MetaReq(BaseModel):
    name: str | None = None
    url: str | None = None
    tags: list[str] | None = None


class SettingsReq(BaseModel):
    gemini_api_key: str | None = None
    brave_api_key: str | None = None
    auto_push: bool | None = None
    font_path: str | None = None
    github_repo: str | None = None


class SyncReq(BaseModel):
    message: str = "Update icons"


# ---------- API ----------

@app.get("/api/status")
def status():
    s = load_settings()
    return {
        "ai": ai.status(),
        "default_style": DEFAULT_STYLE,
        "settings": {
            "gemini": bool(s["gemini_api_key"]),
            "brave": bool(s["brave_api_key"]),
            "auto_push": s["auto_push"],
            "font_path": s["font_path"],
            "github_repo": s["github_repo"],
        },
    }


@app.post("/api/settings")
def settings(req: SettingsReq):
    save_settings(req.model_dump())
    return status()


@app.post("/api/parse")
def parse(req: ParseReq):
    return {"items": parse_bulk(req.text)}


@app.post("/api/search")
async def search(req: SearchReq):
    if not req.name and not req.url:
        raise HTTPException(400, "name or url required")
    return await run_search(req.name, req.url, load_settings(), include_web=req.web)


@app.get("/api/source/{source_id}.png")
def source_png(source_id: str):
    p = source_path(source_id)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p, media_type="image/png")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    data = await file.read()
    try:
        return await asyncio.to_thread(store_source, data, file.content_type or "", "upload")
    except Exception as e:
        raise HTTPException(400, f"Could not read image: {e}")


@app.post("/api/fetch-url")
async def fetch_url(req: UrlReq):
    try:
        async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True) as c:
            r = await c.get(req.url, timeout=15)
            r.raise_for_status()
        return await asyncio.to_thread(store_source, r.content, r.headers.get("content-type", ""), "image url")
    except Exception as e:
        raise HTTPException(400, f"Could not fetch image: {e}")


@app.post("/api/generate")
async def generate(req: GenReq):
    s = load_settings()
    if not s["gemini_api_key"]:
        raise HTTPException(400, "Add a Gemini API key in Settings to generate icons.")
    from .gemini import generate_icon
    try:
        data = await generate_icon(req.name, req.prompt, s)
    except Exception as e:
        raise HTTPException(502, str(e))  # messages from gemini.py never contain the key
    return await asyncio.to_thread(store_source, data, "image/png", "AI generated")


def _render(source_id: str, style: dict) -> Image.Image:
    return render_master(load_source(source_id), style, load_settings(), source_key=source_id)


@app.post("/api/preview")
async def preview(req: PreviewReq):
    try:
        master = await asyncio.to_thread(_render, req.source_id, req.style)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    img = master.resize((req.size, req.size), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/save")
async def save(req: SaveReq):
    master = await asyncio.to_thread(_render, req.source_id, req.style)
    src = load_source(req.source_id)
    entry = await asyncio.to_thread(
        library.save_icon, req.name.strip() or "icon", src, render_sizes(master), url=req.url, tags=req.tags,
        style=req.style, origin=req.origin, slug=req.slug, overwrite=req.overwrite,
    )
    s = load_settings()
    if s["auto_push"]:
        entry["git"] = await asyncio.to_thread(library.git_sync, f"Add icon: {entry['name']}")
    return entry


@app.get("/api/library")
def get_library():
    lib = library.load()
    repo = load_settings()["github_repo"]
    lib["cdn_base"] = f"https://cdn.jsdelivr.net/gh/{repo}@main/icons" if repo else ""
    lib["raw_base"] = f"https://raw.githubusercontent.com/{repo}/main/icons" if repo else ""
    return lib


@app.patch("/api/library/{slug}")
def patch_meta(slug: str, req: MetaReq):
    try:
        return library.update_meta(slug, **req.model_dump())
    except KeyError:
        raise HTTPException(404)


@app.delete("/api/library/{slug}")
def delete(slug: str):
    if not library.delete_icon(slug):
        raise HTTPException(404)
    return {"ok": True}


@app.post("/api/git/sync")
async def sync(req: SyncReq):
    return await asyncio.to_thread(library.git_sync, req.message)


@app.get("/api/default-style")
def default_style():
    return merged_style({})


@app.exception_handler(RuntimeError)
async def runtime_error(_, exc: RuntimeError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.middleware("http")
async def revalidate_ui(request, call_next):
    """Make the browser revalidate the UI files on every load. Without this it can keep an old
    app.js after an update while loading the new index.html, and the page breaks."""
    response = await call_next(request)
    if not request.url.path.startswith(("/api/", "/icons/")):
        response.headers["Cache-Control"] = "no-cache"
    return response


ICONS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/icons", StaticFiles(directory=ICONS_DIR), name="icons")
app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
