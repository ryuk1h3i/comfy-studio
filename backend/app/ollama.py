import asyncio

import httpx
from fastapi import HTTPException

from .config import OLLAMA_MODEL, OLLAMA_SYSTEM_PROMPT, OLLAMA_URL
from .connections import current_ollama
from .db import session

LIMIT = asyncio.Semaphore(2)


def configured():
    with session() as database:
        connection = current_ollama(database, {"url": OLLAMA_URL, "model": OLLAMA_MODEL})
    return bool(connection["url"] and connection["model"])


async def improve(text, media_type):
    with session() as database:
        connection = current_ollama(database, {"url": OLLAMA_URL, "model": OLLAMA_MODEL})
    if not connection["url"] or not connection["model"]:
        raise HTTPException(503, "Assistente prompt non configurato")
    if not text.strip():
        raise HTTPException(400, "Scrivi una bozza del prompt")
    if LIMIT.locked():
        raise HTTPException(429, "Assistente occupato. Riprova tra poco.")
    target = "un video da immagine: descrivi movimento, camera e progressione nel tempo" if media_type == "video" else "un'immagine: descrivi soggetto, composizione e luce secondo la bozza"
    system = f"{OLLAMA_SYSTEM_PROMPT}\nIl prompt e per {target}. Rispondi solo con il prompt finale, senza commenti, prefissi o markdown."
    try:
        async with LIMIT, asyncio.timeout(45), httpx.AsyncClient(base_url=connection["url"], timeout=40, trust_env=False) as client:
            response = await client.post("/api/chat", json={"model": connection["model"], "stream": False,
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


async def models(url):
    try:
        async with asyncio.timeout(8), httpx.AsyncClient(base_url=url, timeout=6, trust_env=False) as client:
            response = await client.get("/api/tags")
            response.raise_for_status()
            entries = response.json()["models"]
            if not isinstance(entries, list):
                raise ValueError("Catalogo non valido")
            return sorted({name for entry in entries if isinstance(entry, dict)
                           if isinstance(name := entry.get("name") or entry.get("model"), str) and 0 < len(name) <= 255})
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "Impossibile leggere i modelli Ollama. Verifica URL e raggiungibilita.") from None