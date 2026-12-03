# IconForge

Search, edit and manage square logo icons for bookmarks, start pages and launchers.
The icons live in this repo, so every PC sees the same library and every icon has a permanent link.

```
https://cdn.jsdelivr.net/gh/<owner>/iconforge@main/icons/512/<name>.png
```

## What it does

1. **Search.** Type names, URLs or a bulk list. IconForge searches, in order:
   - icon libraries: [dashboard-icons](https://github.com/homarr-labs/dashboard-icons), [selfh.st icons](https://selfh.st/icons/), [Simple Icons](https://simpleicons.org), [Iconify](https://iconify.design)
   - the website itself: apple-touch-icon, web manifest icons, `<link rel=icon>`, og:image, favicon, and the DuckDuckGo and Google favicon services
   - web image search through the Brave Search API (needs a key)
   - manual: upload, paste (Ctrl+V), drag and drop, image URL, or AI generation through Gemini
2. **Pick.** Candidates show in a grid grouped by source, with their resolution (low-res ones are flagged).
3. **Edit.** Background (auto, solid, gradient or none), corner radius, padding, nudge, border, shadow, recolour, background removal (colour key or AI), upscaling (AI or plain), and a text label.
4. **Save.** Writes `icons/256/` and `icons/512/`, keeps the original in `icons/source/`, and records the name, URL, tags and style in `library.json`, so any icon can be re-edited later.
5. **Sync.** Commit and push from the UI, or turn on auto-push in Settings.

Every push also updates the **gallery** on GitHub Pages: search the library and click an icon to copy its link.

## Install (Windows)

You need [Git for Windows](https://git-scm.com/download/win).

```bash
git clone https://github.com/<owner>/iconforge.git
```

Then double-click `start.bat`. On first run it installs [uv](https://docs.astral.sh/uv/), which installs Python and the dependencies. The UI opens at http://127.0.0.1:8765.

### GPU features (AI background removal and AI upscaling)

Optional. Without them, IconForge falls back to colour-key background removal and plain Lanczos resizing.

```bash
uv sync --extra ai
```

This pulls CUDA 12.4 torch from the PyTorch index (configured in `pyproject.toml`), so no separate torch install is needed.
Needs an NVIDIA driver that supports CUDA 12.4 or newer.

Models download on first use, into `.cache/models` (Real-ESRGAN) and `~/.rembg/models` (BiRefNet, about 1 GB). The header shows which features are active and which GPU is in use.

### API keys (optional)

Add these under **Settings** in the UI. They're stored only in `config.local.json` on that PC, which git ignores.

| Key | What it enables | Where to get it |
|---|---|---|
| Gemini | Turning a name into its official website, and AI icon generation | [aistudio.google.com](https://aistudio.google.com/apikey) |
| Brave Search | Web image search | [brave.com/search/api](https://brave.com/search/api/) |

## Command line

```bash
uv run iconforge add GitHub "1337x | 1337x.to" real-debrid.com
```

```bash
uv run iconforge add -f list.txt --push
```

```bash
uv run iconforge import "D:\Drive\Website Logos"
```

```bash
uv run iconforge sync
```

- `add` takes the best candidate for each entry and applies the default style. Use the UI when you want to choose.
- `import` keeps logos as they are and only makes them square. Add `--restyle` to apply the house style instead.

## Default style

A dark rounded square (`#1c1c1e`, 22% radius) with the logo centred and 16% padding. With **Auto** background, a logo that already has an opaque background keeps it, extended to the edges. A dark transparent logo gets a light background instead. Change the defaults in `iconforge/config.py` (`DEFAULT_STYLE`).

## Layout

```
icons/256/<slug>.png     finished icons
icons/512/<slug>.png
icons/source/<slug>.png  originals, used for re-editing
library.json             name, url, tags, style per icon
iconforge/               app (FastAPI backend + static UI)
site/                    GitHub Pages gallery
```
