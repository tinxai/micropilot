"""Optional OpenRouter-compatible LLM client. Foundation model weights stay frozen; the LLM is used only for
language understanding / narration. All numbers come from the scientific tools. Returns None when disabled."""
from __future__ import annotations

import base64
import json
import logging
from typing import Any

import httpx

from . import config

log = logging.getLogger("micropilot.llm")


def enabled() -> bool:
    return config.LLM_ENABLED


async def chat(system: str, user: str, json_mode: bool = False, image_png: bytes | None = None, timeout: float = 40.0) -> str | None:
    if not enabled():
        return None
    content: Any = user
    if image_png:
        b64 = base64.b64encode(image_png).decode()
        content = [{"type": "text", "text": user}, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]
    body = {"model": config.LLM_MODEL, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "temperature": 0.1}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(f"{config.LLM_BASE_URL}/chat/completions", json=body,
                             headers={"Authorization": f"Bearer {config.LLM_API_KEY}"})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
    except Exception as e:  # noqa: BLE001
        log.warning("LLM call failed, falling back to deterministic mode: %s", e)
        return None


async def chat_json(system: str, user: str, **kw) -> dict | None:
    txt = await chat(system, user, json_mode=True, **kw)
    if not txt:
        return None
    try:
        return json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
    except Exception:  # noqa: BLE001
        return None
