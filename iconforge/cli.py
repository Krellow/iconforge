"""Command line.

  iconforge                      start the web UI (same as `iconforge serve`)
  iconforge add NAME_OR_URL...   bulk: search, take the best candidate, save with the default style
  iconforge add -f list.txt      same, one entry per line ("Name", "url" or "Name | url")
  iconforge import FOLDER        import existing logo files into the library
  iconforge sync                 commit + push library changes
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import webbrowser
from pathlib import Path

from PIL import Image

from . import library
from .config import load_settings
from .imaging import decode
from .render import render_master, render_sizes
from .search import cand_path, parse_bulk, parse_line, search

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".ico", ".svg", ".gif", ".bmp"}

# Imported logos are already finished icons: keep them as they are, just make them square.
AS_IS_STYLE = {"bg": {"mode": "transparent"}, "radius": 0, "padding": 0, "trim": False, "upscale": "auto"}


def cmd_serve(args) -> None:
    import uvicorn
    url = f"http://127.0.0.1:{args.port}"
    if not args.no_browser:
        import threading
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"IconForge running at {url}  (Ctrl+C to stop)")
    uvicorn.run("iconforge.app:app", host="127.0.0.1", port=args.port, log_level="warning")


def cmd_add(args) -> None:
    items = []
    if args.file:
        items += parse_bulk(Path(args.file).read_text(encoding="utf-8"))
    items += [p for p in (parse_line(x) for x in args.items) if p]
    if not items:
        sys.exit("Nothing to add.")
    settings = load_settings()
    for it in items:
        res = asyncio.run(search(it["name"], it["url"], settings, include_web=not args.no_web))
        cands = res["candidates"]
        if not cands:
            print(f"  ✗ {it['name']}: no candidates found")
            continue
        best = cands[0]
        style = {}
        if best["source"] == "simple-icons" and best["extra"].get("hex"):
            style["recolor"] = "#" + best["extra"]["hex"]
        src = Image.open(cand_path(best["id"])).convert("RGBA")
        master = render_master(src, style, settings, source_key=best["id"])
        entry = library.save_icon(it["name"], src, render_sizes(master), url=res["url"], style=style,
                                  origin=best["source"])
        print(f"  ✓ {it['name']} -> icons/256/{entry['slug']}.png  (from {best['source']}, {len(cands)} candidates)")
    if args.push:
        print(library.git_sync(f"Add {len(items)} icons")["log"])


def cmd_import(args) -> None:
    folder = Path(args.folder)
    files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in IMAGE_EXT)
    if not files:
        sys.exit(f"No images found in {folder}")
    lib = library.load()
    existing = {e["name"].lower() for e in lib["icons"].values()}
    settings = load_settings()
    style = {} if args.restyle else AS_IS_STYLE
    added = skipped = 0
    for f in files:
        name = f.stem.replace("_", " ").strip()
        for junk in ("-logo", " logo", "_logo", "-icon", " icon"):
            if name.lower().endswith(junk):
                name = name[: -len(junk)]
        if name.lower() in existing and not args.overwrite:
            skipped += 1
            continue
        try:
            src = decode(f.read_bytes(), "image/svg+xml" if f.suffix.lower() == ".svg" else "")
        except Exception as e:
            print(f"  ✗ {f.name}: {e}")
            continue
        if not args.restyle:
            src = square_pad(src)
        master = render_master(src, style, settings)
        library.save_icon(name, src, render_sizes(master), style=style, origin=f"import:{f.name}",
                          tags=["imported"])
        existing.add(name.lower())
        added += 1
        print(f"  ✓ {f.name} -> {name}")
    print(f"Imported {added}, skipped {skipped} already in library.")


def square_pad(img: Image.Image) -> Image.Image:
    """Pad to a square with transparency (or the edge colour for opaque images)."""
    w, h = img.size
    if w == h:
        return img
    from .render import edge_info
    edge, opaque = edge_info(img)
    s = max(w, h)
    canvas = Image.new("RGBA", (s, s), edge + (255,) if opaque else (0, 0, 0, 0))
    canvas.paste(img, ((s - w) // 2, (s - h) // 2), img)
    return canvas


def cmd_sync(args) -> None:
    r = library.git_sync(args.message)
    print(r["log"] or "Nothing to sync.")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="iconforge", description="Search, edit and manage logo icons.")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("serve", help="start the web UI")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    s.set_defaults(func=cmd_serve)

    a = sub.add_parser("add", help="auto-add icons (best candidate, default style)")
    a.add_argument("items", nargs="*", help='names or URLs, e.g. GitHub "1337x | 1337x.to"')
    a.add_argument("-f", "--file", help="text file with one entry per line")
    a.add_argument("--no-web", action="store_true", help="skip web image search")
    a.add_argument("--push", action="store_true", help="commit + push when done")
    a.set_defaults(func=cmd_add)

    i = sub.add_parser("import", help="import a folder of existing logos")
    i.add_argument("folder")
    i.add_argument("--restyle", action="store_true", help="apply the default style instead of keeping as-is")
    i.add_argument("--overwrite", action="store_true", help="replace icons with the same name")
    i.set_defaults(func=cmd_import)

    y = sub.add_parser("sync", help="commit + push the library")
    y.add_argument("-m", "--message", default="Update icons")
    y.set_defaults(func=cmd_sync)

    args = p.parse_args(argv)
    if not args.cmd:
        args = p.parse_args(["serve", *(argv or [])])
    args.func(args)


if __name__ == "__main__":
    main()
