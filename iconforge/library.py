"""The icon library: icons/{256,source}/<slug>.png + library.json (name, url, tags, style).

The untouched source image and the style are kept, so any icon can be re-edited later.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
from datetime import datetime, timezone

from PIL import Image

from .config import ICONS_DIR, LIBRARY_FILE, ROOT, SIZES

_lock = threading.Lock()


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "icon"


def load() -> dict:
    if LIBRARY_FILE.exists():
        return json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))
    return {"version": 1, "icons": {}}


def _write(lib: dict) -> None:
    lib["icons"] = dict(sorted(lib["icons"].items()))
    # newline="\n": keep LF on Windows too, so saves from different PCs don't rewrite every line.
    LIBRARY_FILE.write_text(json.dumps(lib, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def unique_slug(name: str, lib: dict, keep: str | None = None) -> str:
    base = slugify(name)
    slug, n = base, 2
    while slug in lib["icons"] and slug != keep:
        slug, n = f"{base}-{n}", n + 1
    return slug


def save_icon(name: str, source: Image.Image, rendered: dict[int, Image.Image], *, url: str = "",
              tags: list[str] | None = None, style: dict | None = None, origin: str = "",
              slug: str | None = None, overwrite: bool = False) -> dict:
    with _lock:
        lib = load()
        if slug and (overwrite or slug not in lib["icons"]):
            pass
        else:
            slug = unique_slug(name, lib)
        for size, img in rendered.items():
            d = ICONS_DIR / str(size)
            d.mkdir(parents=True, exist_ok=True)
            img.save(d / f"{slug}.png", "PNG", optimize=True)
        src_dir = ICONS_DIR / "source"
        src_dir.mkdir(parents=True, exist_ok=True)
        src = source
        if max(src.size) > 1024:  # keep sources reasonable in git
            src = src.copy()
            src.thumbnail((1024, 1024), Image.LANCZOS)
        src.save(src_dir / f"{slug}.png", "PNG", optimize=True)
        prev = lib["icons"].get(slug, {})
        entry = {
            "name": name,
            "url": url or prev.get("url", ""),
            "tags": tags if tags is not None else prev.get("tags", []),
            "origin": origin or prev.get("origin", ""),
            "style": style or {},
            "sizes": list(SIZES),
            "created": prev.get("created") or now(),
            "updated": now(),
        }
        lib["icons"][slug] = entry
        _write(lib)
    return {"slug": slug, **entry}


def delete_icon(slug: str) -> bool:
    with _lock:
        lib = load()
        if slug not in lib["icons"]:
            return False
        del lib["icons"][slug]
        for sub in [*map(str, SIZES), "source"]:
            (ICONS_DIR / sub / f"{slug}.png").unlink(missing_ok=True)
        _write(lib)
    return True


def update_meta(slug: str, **fields) -> dict:
    with _lock:
        lib = load()
        entry = lib["icons"][slug]
        entry.update({k: v for k, v in fields.items() if v is not None})
        entry["updated"] = now()
        _write(lib)
    return {"slug": slug, **entry}


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- git ----------

def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=120)


def git_sync(message: str = "Update icons", push: bool = True) -> dict:
    """Commit library changes and (optionally) pull --rebase + push."""
    git("add", "icons", "library.json")
    staged = git("diff", "--cached", "--quiet").returncode != 0
    log = []
    if staged:
        r = git("commit", "-m", message)
        log.append(r.stdout + r.stderr)
    if push:
        r = git("pull", "--rebase", "--autostash")
        log.append(r.stdout + r.stderr)
        r = git("push")
        log.append(r.stdout + r.stderr)
        ok = r.returncode == 0
    else:
        ok = True
    return {"committed": staged, "ok": ok, "log": "\n".join(l.strip() for l in log if l.strip())}
