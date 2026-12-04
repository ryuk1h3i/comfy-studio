import argparse
import asyncio
import copy
from contextlib import nullcontext, suppress
import fcntl
import hashlib
import json
import logging
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from websockets.asyncio.client import connect
from sqlalchemy import select, text

from .config import DATA, JOB_TIMEOUT
from .connections import current_nodes
from .db import Asset, Job, JobTiming, engine, initialize, now, session
from .jobs import claim
from .storage import MAX_VIDEO_BYTES, location, store, store_video
from .video import extension_context, join_extension, validate_upscale_source
from .workflows import EXTEND_CONTEXT, INPUT_NODES, OUTPUT_NODES, VIDEO_INPUTS, VIDEO_OUTPUTS, input_field

LOGGER = logging.getLogger("studio.worker")
UPLOAD_BACKOFF = 15


def update(job_id, **values):
    with session() as database:
        job = database.get(Job, job_id)
        for key, value in values.items():
            setattr(job, key, value)
        job.updated = now()
        if values.get("status") in {"succeeded", "failed"}:
            timing = database.get(JobTiming, job_id)
            if timing and timing.finished is None:
                timing.finished = job.updated


async def recover():
    with session() as database:
        pending = list(database.scalars(select(Job).where(Job.status.in_(["submitting", "running", "needs_attention"]))))
        nodes = current_nodes(database)
    for job in pending:
        url = job.comfy_url or nodes.get(job.comfy_node or "default", {}).get("url")
        if job.comfy_id and url:
            if job.status == "needs_attention":
                with session() as database:
                    row = database.scalar(select(Job).where(Job.id == job.id).with_for_update())
                    if row.status != "needs_attention":
                        continue
                    row.status = "running"
            yield job, url
        else:
            update(job.id, status="needs_attention", progress="Verifica necessaria",
                   error="Controlla il nodo ComfyUI assegnato. Nessuna risottomissione automatica.")


async def execute(client, job):
    with session() as database:
        if not database.get(JobTiming, job.id):
            database.add(JobTiming(job_id=job.id))
    graph = copy.deepcopy(job.workflow)
    try:
        if job.input_id:
            is_video = job.operation in VIDEO_INPUTS
            with session() as database:
                asset = database.get(Asset, job.input_id)
                path = location(asset, "original" if is_video else "working")
            if job.operation == "video_extend":
                data = await asyncio.to_thread(extension_context, path, job.settings["video_width"], job.settings["video_height"],
                                               job.settings.get("extension_context_frames", EXTEND_CONTEXT))
            elif job.operation == "video_upscale":
                await asyncio.to_thread(validate_upscale_source, path, job.settings["upscale_factor"])
                data = None
            else:
                data = path.read_bytes()
            extension, mime = ("mp4", "video/mp4") if is_video else ("png", "image/png")
            with path.open("rb") if data is None else nullcontext(data) as media:
                uploaded = await client.post("/upload/image", files={"image": (f"studio-{job.id}.{extension}", media, mime)},
                                             data={"type": "input", "overwrite": "false"})
            uploaded.raise_for_status()
            item = uploaded.json()
            graph[INPUT_NODES[job.operation]]["inputs"][input_field(job.operation)] = "/".join(filter(None, [item.get("subfolder"), item["name"]]))
    except Exception as error:
        if isinstance(error, httpx.TransportError) or (isinstance(error, httpx.HTTPStatusError) and error.response.status_code >= 500):
            update(job.id, status="queued", comfy_node=None, comfy_url=None, progress="Upload non disponibile, in attesa di un nodo", error="")
            return True
        detail = str(error) if job.operation == "video_upscale" and isinstance(error, ValueError) else type(error).__name__
        update(job.id, status="failed", error=f"Upload fallito: {detail}")
        return
    update(job.id, workflow=graph, workflow_hash=hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest(), progress="Invio a ComfyUI")
    try:
        response = await client.post("/prompt", json={"prompt": graph, "client_id": job.id,
                                                    "extra_data": {"studio_job_id": job.id}})
        if 400 <= response.status_code < 500:
            update(job.id, status="failed", error=f"Workflow rifiutato: HTTP {response.status_code}. {response.text[:1800]}")
            return
        response.raise_for_status()
        job.comfy_id = response.json()["prompt_id"]
        update(job.id, comfy_id=job.comfy_id, status="running", progress="In coda ComfyUI / elaborazione")
    except Exception as error:
        update(job.id, status="needs_attention", error=f"Invio incerto: {type(error).__name__}. Controlla ComfyUI prima di risolvere il job.")
        return
    await monitor(client, job)


def progress_event(job_id, comfy_id, message):
    data = message.get("data", {})
    if data.get("prompt_id") != comfy_id:
        return
    if message.get("type") == "progress":
        value, maximum = data.get("value"), data.get("max")
        if isinstance(value, (int, float)) and isinstance(maximum, (int, float)) and 0 <= value <= maximum and maximum > 0:
            update(job_id, progress=f"Passi {int(value)}/{int(maximum)}")
    elif message.get("type") == "executing" and data.get("node") is not None:
        update(job_id, progress="Elaborazione nodo " + str(data["node"]))


async def watch_progress(job, url):
    parts = urlsplit(url)
    query = urlencode([*parse_qsl(parts.query), ("clientId", job.id)])
    address = urlunsplit(("wss" if parts.scheme == "https" else "ws", parts.netloc, parts.path.rstrip("/") + "/ws", query, ""))
    while True:
        try:
            async with connect(address, open_timeout=10, max_size=2 * 1024 * 1024) as websocket:
                async for message in websocket:
                    if isinstance(message, str):
                        try:
                            progress_event(job.id, job.comfy_id, json.loads(message))
                        except (ValueError, TypeError, AttributeError):
                            continue
        except Exception as error:
            LOGGER.debug("Avanzamento live non disponibile: %s", type(error).__name__)
            await asyncio.sleep(3)


async def monitor(client, job):
    listener = asyncio.create_task(watch_progress(job, str(client.base_url)))
    try:
        await monitor_history(client, job)
    finally:
        listener.cancel()
        with suppress(asyncio.CancelledError):
            await listener


def output_files(history, operation):
    output = history.get("outputs", {}).get(OUTPUT_NODES[operation], {})
    if operation not in VIDEO_OUTPUTS:
        return output.get("images", [])
    for key in ("video", "videos", "gifs", "images"):
        files = [item for item in output.get(key, []) if isinstance(item, dict)
                 and str(item.get("filename", "")).lower().endswith(".mp4")]
        if files:
            return files
    return []


async def video_download(client, params):
    data = bytearray()
    async with client.stream("GET", "/view", params=params) as response:
        response.raise_for_status()
        async for chunk in response.aiter_bytes(65536):
            if len(data) + len(chunk) > MAX_VIDEO_BYTES:
                raise ValueError("Video troppo grande")
            data.extend(chunk)
    return data


async def monitor_history(client, job):
    deadline = time.monotonic() + JOB_TIMEOUT
    try:
        while time.monotonic() < deadline:
            response = await client.get(f"/history/{job.comfy_id}")
            response.raise_for_status()
            history = response.json().get(job.comfy_id)
            if history:
                status = history.get("status", {})
                errors = [data for event, data in status.get("messages", []) if event in {"execution_error", "execution_interrupted"}]
                if status.get("status_str") == "error" or errors:
                    message = "\n".join(str(item.get("exception_message", "Esecuzione interrotta")) for item in errors)
                    if any(marker in message.lower() for marker in ("out of memory", "outofmemory", "allocation")):
                        message = "Memoria insufficiente: riduci risoluzione o fattore upscale. " + message
                    update(job.id, status="failed", error=message[:2000] or "Errore ComfyUI")
                    return
                if status.get("completed"):
                    is_video = job.operation in VIDEO_OUTPUTS
                    outputs = output_files(history, job.operation)
                    if not outputs:
                        update(job.id, status="failed", error="Il workflow non ha restituito un MP4" if is_video else "Il workflow non ha restituito immagini")
                        return
                    update(job.id, progress="Salvataggio risultati")
                    for index, output in enumerate(outputs):
                        output_key = f"{job.id}:{index}"
                        with session() as database:
                            if database.scalar(select(Asset.id).where(Asset.output_key == output_key)):
                                continue
                        params = {key: output[key] for key in ("filename", "subfolder", "type") if key in output}
                        if is_video:
                            data = await video_download(client, params)
                            await asyncio.to_thread(save_video, data, output["filename"], job, output_key)
                        else:
                            result = await client.get("/view", params=params)
                            result.raise_for_status()
                            with session() as database:
                                store(database, result.content, output["filename"], "edit", job, output_key)
                    update(job.id, status="succeeded", progress="Completato", error="")
                    return
            await asyncio.sleep(2)
        update(job.id, status="needs_attention", error="Tempo massimo superato. Il lavoro potrebbe essere ancora attivo.")
    except Exception as error:
        LOGGER.warning("Recupero job %s: %s", job.id, type(error).__name__)
        update(job.id, status="needs_attention", error=f"Recupero necessario: {type(error).__name__}. La generazione non verra ripetuta automaticamente.")


def save_video(data, filename, job, output_key):
    if job.operation == "video_extend":
        with session() as database:
            source = location(database.get(Asset, job.input_id))
        data = join_extension(source, data, job.settings.get("extension_context_frames", EXTEND_CONTEXT))
    with session() as database:
        store_video(database, data, filename, job, output_key)


async def node_state(client):
    try:
        response = await client.get("/queue", timeout=3)
        response.raise_for_status()
        payload = response.json()
        if not all(isinstance(payload[key], list) for key in ("queue_running", "queue_pending")):
            return "offline"
        return "busy" if payload["queue_running"] or payload["queue_pending"] else "idle"
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return "offline"


async def run_assigned(url, job, handler):
    try:
        async with httpx.AsyncClient(base_url=url, timeout=60, trust_env=False) as client:
            return await handler(client, job)
    except Exception:
        LOGGER.exception("Errore nel job %s", job.id)
        update(job.id, status="needs_attention", error="Verifica lo stato del job sul nodo assegnato.")


async def probe_node(url):
    async with httpx.AsyncClient(base_url=url, timeout=8, trust_env=False) as client:
        return await node_state(client)


async def generation_loop():
    tasks = {}
    cooldown = {}
    try:
        async for job, url in recover():
            tasks[asyncio.create_task(run_assigned(url, job, monitor))] = (job.comfy_node or "default", url)
        while True:
            now_seconds = time.monotonic()
            cooldown = {url: expires for url, expires in cooldown.items() if expires > now_seconds}
            for task, (_, url) in list(tasks.items()):
                if task.done():
                    del tasks[task]
                    if task.result():
                        cooldown[url] = now_seconds + UPLOAD_BACKOFF
            with session() as database:
                nodes = current_nodes(database)
            occupied_ids = {identity for identity, _ in tasks.values()}
            occupied_urls = {url for _, url in tasks.values()}
            candidates = [(identity, node["url"]) for identity, node in nodes.items()
                          if identity not in occupied_ids and node["url"] not in occupied_urls and node["url"] not in cooldown]
            states = await asyncio.gather(*(probe_node(url) for _, url in candidates))
            available = {identity: url for (identity, url), state in zip(candidates, states) if state == "idle"}
            while available:
                with session() as database:
                    job = claim(database, available)
                if not job:
                    break
                identity = job.comfy_node
                url = available.pop(identity)
                tasks[asyncio.create_task(run_assigned(url, job, execute))] = (identity, url)
            await asyncio.sleep(2)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["generation", "analysis"])
    args = parser.parse_args()
    initialize()
    lock_number = 913743 if args.mode == "generation" else 913744
    with engine.connect() as connection, (DATA / f".{args.mode}.lock").open("a") as lock:
        if engine.dialect.name == "postgresql":
            if not connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_number}).scalar():
                raise RuntimeError("Worker gia attivo")
        else:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.mode == "analysis":
            from .ml import analysis_loop
            asyncio.run(analysis_loop())
        else:
            asyncio.run(generation_loop())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()