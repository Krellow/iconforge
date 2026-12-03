"""Free-tier Gemini helpers: resolve a name to its official site, and generate an icon image."""
from __future__ import annotations

import base64
import json

import httpx

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


async def _generate(client: httpx.AsyncClient, model: str, key: str, body: dict) -> dict:
    r = await client.post(API.format(model=model), params={"key": key}, json=body, timeout=60)
    r.raise_for_status()
    return r.json()


async def resolve_site(client: httpx.AsyncClient, name: str, settings: dict) -> str:
    prompt = (
        f'What is the official website URL of "{name}" (a website, app, service or tool)? '
        'Reply as JSON: {"url": "https://..."} or {"url": ""} if unsure.'
    )
    data = await _generate(client, settings["gemini_model"], settings["gemini_api_key"], {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
    })
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    return (json.loads(text).get("url") or "").strip()


async def generate_icon(name: str, prompt: str, settings: dict) -> bytes:
    """Generate a square logo image. Model is configurable (gemini_image_model in config.local.json)."""
    model = settings.get("gemini_image_model") or "gemini-2.5-flash-image"
    full = prompt or (
        f"A clean, modern, flat app icon logo for '{name}'. Single centred symbol, bold simple shapes, "
        "solid plain background, no text, no border, square 1:1."
    )
    async with httpx.AsyncClient() as client:
        data = await _generate(client, model, settings["gemini_api_key"], {
            "contents": [{"parts": [{"text": full}]}],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        })
    for part in data["candidates"][0]["content"]["parts"]:
        inline = part.get("inlineData") or part.get("inline_data")
        if inline:
            return base64.b64decode(inline["data"])
    raise RuntimeError("Gemini returned no image (the free tier may not include image generation).")
