"""Find candidate icons for a name or URL.

Order (each tier tagged so the UI can group them):
  1. icon libraries  - dashboard-icons, selfh.st icons, Simple Icons, Iconify
  2. the site itself - apple-touch-icon, manifest icons, <link rel=icon>, og:image, favicon services
  3. web image search - Brave Search API (only if a key is configured)
Every candidate is downloaded and decoded so broken links are dropped and real sizes are known.
"""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from .config import CACHE_DIR
from .imaging import decode, is_svg, to_png_bytes

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
JSDELIVR = "https://cdn.jsdelivr.net"
INDEX_TTL = 24 * 3600

INDEXES = {
    "dashboard-icons": f"{JSDELIVR}/gh/homarr-labs/dashboard-icons@main/tree.json",
    "selfhst": f"{JSDELIVR}/gh/selfhst/icons@main/index.json",
    "simple-icons": f"{JSDELIVR}/npm/simple-icons@latest/data/simple-icons.json",
}
TIER_ORDER = {"library": 0, "site": 1, "web": 2}
CAND_DIR = CACHE_DIR / "candidates"


@dataclass
class Candidate:
    url: str
    source: str            # e.g. "dashboard-icons", "site:apple-touch-icon"
    tier: str              # library | site | web
    label: str = ""
    id: str = ""
    width: int = 0
    height: int = 0
    vector: bool = False
    score: float = 0.0
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        self.id = self.id or hashlib.sha1(self.url.encode()).hexdigest()[:16]


# ---------- input parsing ----------

URLISH = re.compile(r"^(https?://)?([a-z0-9-]+\.)+[a-z]{2,}(/.*)?$", re.I)


def parse_line(line: str) -> dict | None:
    """'Name', 'url', 'Name | url', 'Name, url' or 'Name url' -> {name, url}."""
    line = line.strip().strip("-*•").strip()
    if not line or line.startswith("#"):
        return None
    parts = [p.strip() for p in re.split(r"\s*[|,\t]\s*", line) if p.strip()]
    if len(parts) == 1 and " " in parts[0] and URLISH.match(parts[0].rsplit(" ", 1)[1]):
        parts = parts[0].rsplit(" ", 1)
    name, url = "", ""
    for p in parts:
        if not url and URLISH.match(p):
            url = p if p.startswith("http") else "https://" + p
        elif not name:
            name = p
    if not name and url:
        name = " ".join(w[:1].upper() + w[1:] for w in name_from_url(url).split("-"))
    return {"name": name, "url": url}


def name_from_url(url: str) -> str:
    host = urlparse(url if "//" in url else "https://" + url).hostname or url
    host = re.sub(r"^(www|app|m)\.", "", host)
    return host.split(".")[0]


def parse_bulk(text: str) -> list[dict]:
    return [p for p in (parse_line(l) for l in text.splitlines()) if p]


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def match_score(query: str, name: str) -> float:
    q, n = norm(query), norm(name)
    if not q or not n:
        return 0
    if q == n:
        return 1.0
    if n.startswith(q):
        return 0.85 - 0.01 * abs(len(n) - len(q))
    if q.startswith(n) and len(n) >= 0.7 * len(q):
        return 0.75 - 0.01 * abs(len(n) - len(q))
    if q in n:
        return 0.7 - 0.01 * abs(len(n) - len(q))
    r = difflib.SequenceMatcher(None, q, n).ratio()
    return r * 0.8 if r > 0.75 else 0


# ---------- index-based libraries ----------

async def load_index(client: httpx.AsyncClient, key: str):
    path = CACHE_DIR / "indexes" / f"{key}.json"
    if path.exists() and time.time() - path.stat().st_mtime < INDEX_TTL:
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        r = await client.get(INDEXES[key], timeout=20)
        r.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(r.text, encoding="utf-8")
        return r.json()
    except Exception:
        if path.exists():  # stale beats nothing
            return json.loads(path.read_text(encoding="utf-8"))
        return None


async def search_dashboard_icons(client, q: str) -> list[Candidate]:
    tree = await load_index(client, "dashboard-icons")
    if not tree:
        return []
    out = []
    pngs = set(tree.get("png", []))
    names = {n.rsplit(".", 1)[0] for n in pngs}
    for n in names:
        base = re.sub(r"-(dark|light)$", "", n)
        s = match_score(q, base)
        if s >= 0.6:
            variant = n[len(base):].lstrip("-")
            svg = f"{n}.svg" in set(tree.get("svg", []))
            url = f"{JSDELIVR}/gh/homarr-labs/dashboard-icons@main/{'svg' if svg else 'png'}/{n}.{'svg' if svg else 'png'}"
            out.append(Candidate(url, "dashboard-icons", "library", label=n, score=s - (0.02 if variant else 0)))
    return out


async def search_selfhst(client, q: str) -> list[Candidate]:
    idx = await load_index(client, "selfhst")
    if not idx:
        return []
    out = []
    for item in idx:
        s = max(match_score(q, item.get("Name", "")), match_score(q, item.get("Reference", "")))
        if s < 0.6:
            continue
        ref = item["Reference"]
        fmt = "svg" if item.get("SVG") == "Yes" else "png"
        out.append(Candidate(f"{JSDELIVR}/gh/selfhst/icons@main/{fmt}/{ref}.{fmt}", "selfh.st", "library",
                             label=item.get("Name", ref), score=s))
        for v in ("light", "dark"):
            if item.get(v.title()) == "Yes":
                out.append(Candidate(f"{JSDELIVR}/gh/selfhst/icons@main/{fmt}/{ref}-{v}.{fmt}", "selfh.st",
                                     "library", label=f"{item.get('Name', ref)} ({v})", score=s - 0.03))
    return out


async def search_simple_icons(client, q: str) -> list[Candidate]:
    data = await load_index(client, "simple-icons")
    if not data:
        return []
    out = []
    for item in data:
        title = item.get("title", "")
        s = max([match_score(q, title)] + [match_score(q, a) for a in item.get("aliases", {}).get("aka", [])])
        if s < 0.6:
            continue
        slug = item.get("slug") or slugify_si(title)
        # Simple Icons are monochrome; colour them with the brand hex.
        url = f"{JSDELIVR}/npm/simple-icons@latest/icons/{slug}.svg"
        out.append(Candidate(url, "simple-icons", "library", label=title, score=s - 0.05,
                             extra={"hex": item.get("hex", "")}))
    return out


def slugify_si(title: str) -> str:
    t = title.lower().replace("+", "plus").replace(".", "dot").replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", t)


BRAND_SETS = "logos,simple-icons,devicon,skill-icons,vscode-icons,cib,fa6-brands,ri,mdi"


async def search_iconify(client, q: str) -> list[Candidate]:
    try:
        r = await client.get("https://api.iconify.design/search",
                             params={"query": q, "limit": 64, "prefixes": BRAND_SETS}, timeout=10)
        icons = r.json().get("icons", [])
    except Exception:
        return []
    out = []
    pref_rank = {p: i for i, p in enumerate(BRAND_SETS.split(","))}
    for i, icon in enumerate(icons[:24]):
        prefix, name = icon.split(":", 1)
        s = match_score(q, re.sub(r"-(icon|logo|wordmark|light|dark|original|plain)$", "", name))
        if s < 0.6:
            continue
        s -= 0.02 * pref_rank.get(prefix, 9) + 0.08
        out.append(Candidate(f"https://api.iconify.design/{prefix}/{name}.svg?height=512", f"iconify:{prefix}",
                             "library", label=icon, score=s))
    return out


# ---------- the site itself ----------

async def resolve_domain(client, name: str, settings: dict) -> str:
    """Name -> official URL. Uses Gemini if configured, otherwise tries name.com."""
    key = settings.get("gemini_api_key")
    if key:
        try:
            from .gemini import resolve_site
            url = await resolve_site(client, name, settings)
            if url:
                return url
        except Exception:
            pass
    guess = f"https://{norm(name)}.com"
    try:
        r = await client.get(guess, timeout=6)
        if r.status_code < 400:
            return str(r.url)
    except Exception:
        pass
    return ""


async def search_site(client, url: str) -> list[Candidate]:
    out: list[Candidate] = []
    host = urlparse(url).hostname or ""
    origin = f"{urlparse(url).scheme or 'https'}://{host}"
    try:
        r = await client.get(url, timeout=10)
        base = str(r.url)
        soup = BeautifulSoup(r.text, "html.parser")
        for link in soup.find_all("link", href=True):
            rel = " ".join(link.get("rel", [])).lower()
            if "icon" in rel or "apple-touch" in rel:
                sizes = link.get("sizes", "")
                kind = "apple-touch-icon" if "apple" in rel else ("mask-icon" if "mask" in rel else "icon")
                out.append(Candidate(urljoin(base, link["href"]), f"site:{kind}", "site",
                                     label=f"{kind} {sizes}".strip(), score=0.6))
            if "manifest" in rel:
                out += await _manifest_icons(client, urljoin(base, link["href"]))
        og = soup.find("meta", property="og:image")
        if og and og.get("content"):
            out.append(Candidate(urljoin(base, og["content"]), "site:og-image", "site", label="og:image", score=0.3))
        origin = f"{urlparse(base).scheme}://{urlparse(base).hostname}"
        host = urlparse(base).hostname or host
    except Exception:
        pass
    out.append(Candidate(f"{origin}/apple-touch-icon.png", "site:apple-touch-icon", "site", label="apple-touch-icon", score=0.55))
    out.append(Candidate(f"{origin}/favicon.ico", "site:favicon", "site", label="favicon.ico", score=0.35))
    bare = re.sub(r"^www\.", "", host)
    out.append(Candidate(f"https://icons.duckduckgo.com/ip3/{bare}.ico", "duckduckgo", "site", label="DuckDuckGo favicon", score=0.3))
    out.append(Candidate(f"https://www.google.com/s2/favicons?domain={bare}&sz=256", "google", "site", label="Google favicon", score=0.3))
    return out


async def _manifest_icons(client, url: str) -> list[Candidate]:
    try:
        m = (await client.get(url, timeout=8)).json()
    except Exception:
        return []
    return [Candidate(urljoin(url, i["src"]), "site:manifest", "site", label=f"manifest {i.get('sizes', '')}", score=0.65)
            for i in m.get("icons", []) if i.get("src")]


# ---------- web image search ----------

async def search_web(client, q: str, settings: dict) -> list[Candidate]:
    key = settings.get("brave_api_key")
    if not key:
        return []
    try:
        r = await client.get("https://api.search.brave.com/res/v1/images/search",
                             params={"q": f"{q} logo icon", "count": 20, "safesearch": "off"},
                             headers={"X-Subscription-Token": key, "Accept": "application/json"}, timeout=12)
        results = r.json().get("results", [])
    except Exception:
        return []
    out = []
    for res in results:
        src = (res.get("properties") or {}).get("url") or (res.get("thumbnail") or {}).get("src")
        if src:
            out.append(Candidate(src, "brave", "web", label=res.get("title", "")[:60], score=0.2))
    return out


# ---------- fetch + validate ----------

def cand_path(cid: str):
    return CAND_DIR / f"{cid}.png"


async def fetch_candidate(client, c: Candidate, sem: asyncio.Semaphore) -> Candidate | None:
    path = cand_path(c.id)
    async with sem:
        try:
            if not path.exists():
                r = await client.get(c.url, timeout=12)
                if r.status_code >= 400 or len(r.content) < 80:
                    return None
                ctype = r.headers.get("content-type", "")
                if "html" in ctype and not is_svg(r.content, ctype):
                    return None
                img = await asyncio.to_thread(decode, r.content, ctype)
                c.vector = is_svg(r.content, ctype)
                path.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(path.write_bytes, to_png_bytes(img))
                (path.with_suffix(".json")).write_text(json.dumps({"vector": c.vector, "url": c.url}))
            else:
                meta = path.with_suffix(".json")
                c.vector = json.loads(meta.read_text()).get("vector", False) if meta.exists() else False
            from PIL import Image
            with Image.open(path) as im:
                c.width, c.height = im.size
        except Exception:
            return None
    if c.width < 16:
        return None
    return c


def quality(c: Candidate) -> float:
    res = 1.0 if c.vector else min(1.0, min(c.width, c.height) / 256)
    squareish = 1.0 - min(1.0, abs(c.width - c.height) / max(c.width, c.height, 1))
    return c.score * 2 + res + squareish * 0.5 - TIER_ORDER[c.tier] * 0.3


async def search(name: str, url: str = "", settings: dict | None = None, include_web: bool = True) -> dict:
    settings = settings or {}
    q = name or name_from_url(url)
    async with httpx.AsyncClient(headers={"User-Agent": UA}, follow_redirects=True, http2=False) as client:
        lib_tasks = [search_dashboard_icons(client, q), search_selfhst(client, q),
                     search_simple_icons(client, q), search_iconify(client, q)]
        site_url = url
        if not site_url and name:
            site_url = await resolve_domain(client, name, settings)
        site_task = search_site(client, site_url) if site_url else asyncio.sleep(0, result=[])
        web_task = search_web(client, q, settings) if include_web else asyncio.sleep(0, result=[])
        groups = await asyncio.gather(*lib_tasks, site_task, web_task)
        cands: dict[str, Candidate] = {}
        for g in groups:
            for c in g:
                if c.id not in cands or cands[c.id].score < c.score:
                    cands[c.id] = c
        # Keep the most promising library hits so we don't download hundreds.
        ranked = sorted(cands.values(), key=lambda c: (TIER_ORDER[c.tier], -c.score))
        ranked = [c for c in ranked if c.tier != "library"] + [c for c in ranked if c.tier == "library"][:30]
        sem = asyncio.Semaphore(12)
        fetched = await asyncio.gather(*(fetch_candidate(client, c, sem) for c in ranked))
    valid = [c for c in fetched if c]
    # Drop pixel-identical duplicates (same icon served from two places).
    seen, unique = set(), []
    for c in sorted(valid, key=quality, reverse=True):
        h = hashlib.md5(cand_path(c.id).read_bytes()).hexdigest()
        if h not in seen:
            seen.add(h)
            unique.append(c)
    return {"name": name, "url": site_url, "candidates": [asdict(c) for c in unique]}
