"""Free-tier Gemini helpers: resolve a name to its official site, and generate an icon image."""
from __future__ import annotations

import base64
import json

import httpx

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def explain_error(status: int, text: str, image: bool = False) -> str:
    """Readable message for a failed Gemini call. Never includes the API key."""
    if status == 429 and "limit: 0" in text:
        what = "image requests" if image else "requests for this model"
        return (f"Your Gemini key's free tier allows 0 {what}: Google only offers this with billing enabled."
                + (" Use 'AI (local, CPU)' or the other sources instead." if image else ""))
    if status == 429:
        return "Gemini quota reached. Try again later."
    if status == 503:
        return "Gemini is overloaded right now (high demand). Try again in a minute."
    if status == 404 and "no longer available" in text:
        return "This Gemini model has been retired. Remove 'gemini_model' from config.local.json to use the default."
    if status in (400, 403) and "API_KEY" in text.upper():
        return "Gemini rejected the API key. Check it under Settings."
    return f"Gemini error {status}."


def headers(key: str) -> dict:
    # Key in a header, not the URL: URLs end up in error messages and logs.
    return {"x-goog-api-key": key}


async def _generate(client: httpx.AsyncClient, model: str, key: str, body: dict, image: bool = False) -> dict:
    try:
        r = await client.post(API.format(model=model), headers=headers(key), json=body, timeout=60)
    except httpx.HTTPError as e:
        raise RuntimeError(f"Could not reach Gemini ({type(e).__name__}).") from None
    if r.status_code >= 400:
        raise RuntimeError(explain_error(r.status_code, r.text, image))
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
    model = settings.get("gemini_image_model") or "gemini-3.1-flash-image"
    full = prompt or (
        f"A clean, modern, flat app icon logo for '{name}'. Single centred symbol, bold simple shapes, "
        "solid plain background, no text, no border, square 1:1."
    )
    async with httpx.AsyncClient() as client:
        data = await _generate(client, model, settings["gemini_api_key"], {
            "contents": [{"parts": [{"text": full}]}],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        }, image=True)
    for part in data["candidates"][0]["content"]["parts"]:
        inline = part.get("inlineData") or part.get("inline_data")
        if inline:
            return base64.b64decode(inline["data"])
    raise RuntimeError("Gemini returned no image (the free tier may not include image generation).")
