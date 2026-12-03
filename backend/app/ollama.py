import asyncio

import httpx
from fastapi import HTTPException

from .config import OLLAMA_MODEL, OLLAMA_SYSTEM_PROMPT, OLLAMA_URL

LIMIT = asyncio.Semaphore(2)


def configured():
    return bool(OLLAMA_URL and OLLAMA_MODEL)


async def improve(text, media_type):
    if not configured():
        raise HTTPException(503, "Assistente prompt non configurato")
    if not text.strip():
        raise HTTPException(400, "Scrivi una bozza del prompt")
    if LIMIT.locked():
        raise HTTPException(429, "Assistente occupato. Riprova tra poco.")
    target = "un video da immagine: descrivi movimento, camera e progressione nel tempo" if media_type == "video" else "un'immagine: descrivi soggetto, composizione e luce secondo la bozza"
    system = f"{OLLAMA_SYSTEM_PROMPT}\nIl prompt e per {target}. Rispondi solo con il prompt finale, senza commenti, prefissi o markdown."
    try:
        async with LIMIT, asyncio.timeout(45), httpx.AsyncClient(base_url=OLLAMA_URL, timeout=40) as client:
            response = await client.post("/api/chat", json={"model": OLLAMA_MODEL, "stream": False,
                                         "options": {"num_predict": 2048}, "messages": [
                                             {"role": "system", "content": system}, {"role": "user", "content": text},
                                         ]})
            response.raise_for_status()
            suggestion = response.json()["message"]["content"]
            if not isinstance(suggestion, str) or not suggestion.strip() or len(suggestion.strip()) > 12000:
                raise ValueError("Risposta non valida")
            return suggestion.strip()
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "Ollama non ha risposto in tempo") from None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "Ollama non disponibile o risposta non valida") from None