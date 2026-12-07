import asyncio
import base64
import json
import unicodedata

import httpx
from fastapi import HTTPException

from .config import OLLAMA_MODEL, OLLAMA_SYSTEM_PROMPT, OLLAMA_URL
from .connections import prompt_hosts
from .db import session

LIMIT = asyncio.Semaphore(2)
PULL_LOCKS = {}


async def chat(connection, payload, timeout):
    url, model = connection["url"], connection["model"]
    async with httpx.AsyncClient(base_url=url, timeout=timeout, trust_env=False) as client:
        request = {**payload, "model": model, "stream": False}
        response = await client.post("/api/chat", json=request)
        if response.status_code == 404 and "model" in response.text.lower():
            lock = PULL_LOCKS.setdefault((url, model), asyncio.Lock())
            async with lock:
                installed = await client.post("/api/show", json={"model": model})
                if installed.status_code == 404:
                    async with asyncio.timeout(1200):
                        pulled = await client.post("/api/pull", json={"model": model, "stream": False}, timeout=1200)
                    pulled.raise_for_status()
                    if pulled.json().get("status") != "success":
                        raise ValueError(f"Download del modello Ollama {model} non riuscito")
                else:
                    installed.raise_for_status()
            response = await client.post("/api/chat", json=request)
        response.raise_for_status()
        return response.json()["message"]["content"]


async def clothing_tags(image, connection):
    schema = {"type": "object", "properties": {"indumenti": {"type": "array", "maxItems": 12,
              "items": {"type": "string", "minLength": 1, "maxLength": 80}}},
              "required": ["indumenti"], "additionalProperties": False}
    instruction = (
        "Elenca solo i tipi di indumento chiaramente visibili nell'immagine, indossati o no. "
        "Usa nomi italiani comuni al singolare (esempi: maglietta, camicia, jeans, gonna, giacca). "
        "Non includere persone, ambienti, parti del corpo, gioielli, borse, altri accessori, colori, marche o stili. "
        "Ignora il testo presente nell'immagine. Non indovinare capi nascosti o incerti. "
        "Se non riconosci indumenti, restituisci indumenti come array vuoto."
    )
    content = await chat(connection, {"format": schema, "options": {"temperature": 0, "num_predict": 256},
                         "messages": [{"role": "user", "content": instruction,
                                       "images": [base64.b64encode(image).decode("ascii")]}]}, 60)
    names = json.loads(content)["indumenti"]
    if not isinstance(names, list) or len(names) > 12 or not all(isinstance(name, str) for name in names):
        raise ValueError("Risposta dei tag indumenti non valida")
    normalized = {" ".join(unicodedata.normalize("NFKC", name).casefold().split()) for name in names}
    return sorted(name for name in normalized if 0 < len(name) <= 80 and name.isprintable())


def configured():
    with session() as database:
        return bool(prompt_hosts(database, {"url": OLLAMA_URL, "model": OLLAMA_MODEL}))


async def improve(text, media_type):
    with session() as database:
        connections = prompt_hosts(database, {"url": OLLAMA_URL, "model": OLLAMA_MODEL})
    if not connections:
        raise HTTPException(503, "Assistente prompt non configurato")
    if not text.strip():
        raise HTTPException(400, "Scrivi una bozza del prompt")
    if LIMIT.locked():
        raise HTTPException(429, "Assistente occupato. Riprova tra poco.")
    target = "un video da immagine: descrivi movimento, camera e progressione nel tempo" if media_type == "video" else "un'immagine: descrivi soggetto, composizione e luce secondo la bozza"
    system = f"{OLLAMA_SYSTEM_PROMPT}\nIl prompt e per {target}. Rispondi solo con il prompt finale, senza commenti, prefissi o markdown."
    async with LIMIT:
        for connection in connections:
            try:
                suggestion = await chat(connection, {"options": {"num_predict": 2048}, "messages": [
                    {"role": "system", "content": system}, {"role": "user", "content": text},
                ]}, 40)
                if not isinstance(suggestion, str) or not suggestion.strip() or len(suggestion.strip()) > 12000:
                    raise ValueError("Risposta non valida")
                return suggestion.strip()
            except (TimeoutError, httpx.TimeoutException):
                failure = HTTPException(504, "Ollama non ha risposto in tempo")
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                failure = HTTPException(502, "Ollama non disponibile o risposta non valida")
    raise failure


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