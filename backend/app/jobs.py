import copy
from sqlalchemy import select
from fastapi import HTTPException

from .config import COMFYUI_NODES, DEFAULTS
from .connections import current_nodes
from .db import Asset, Job, Prompt, Settings, now
from .workflows import INPUT_NODES, VIDEO_INPUTS, VIDEO_OUTPUTS, build, extension_dimensions, input_field, new_seed, seed_input, validate_settings

UPSCALES = {"upscale", "video_upscale"}
VIDEO_CAPABILITIES = {"img2video": "img2video", "video_extend": "img2video", "video_upscale": "upscale"}


def current_settings(database):
    row = database.get(Settings, 1)
    return copy.deepcopy({**DEFAULTS, **(row.value if row else {})})


def enqueue(database, payload):
    existing = database.scalar(select(Job).where(Job.token == payload.token))
    if existing:
        return existing
    operation = payload.operation
    settings = current_settings(database)
    if operation == "video_upscale":
        settings["upscale_factor"] = 2
    settings.update(payload.settings)
    settings = validate_settings(settings)
    asset = database.get(Asset, payload.input_id) if payload.input_id else None
    if payload.input_id and (not asset or asset.deleted):
        raise HTTPException(404, "File non disponibile")
    source = database.get(Job, asset.job_id) if asset and asset.job_id else None
    instruction, addition = payload.instruction.strip(), payload.instruction.strip()
    prompt_id, version = None, None
    template = None
    if payload.action in {"repeat", "vary"}:
        if not source:
            raise HTTPException(400, "Questa azione richiede un risultato")
        settings = copy.deepcopy(source.settings)
        settings["seed"] = new_seed(settings["seed"])
        if payload.action == "repeat":
            operation, instruction = source.operation, source.instruction
            prompt_id, version, addition = source.prompt_id, source.prompt_version, source.addition
            asset = database.get(Asset, source.input_id) if source.input_id else None
            template = source.workflow
        else:
            operation = "edit"
    elif operation == "upscale" and source:
        settings = copy.deepcopy(source.settings)
        settings.update(payload.settings)
        settings = validate_settings(settings)
    if payload.action == "normal" and operation not in UPSCALES:
        selected_id = payload.prompt_id
        if not selected_id and payload.use_active and operation not in VIDEO_OUTPUTS:
            selected_id = settings.get("quick_slots", {}).get(settings.get("active_slot", "0"))
        if selected_id:
            preset = database.get(Prompt, selected_id)
            if not preset or preset.archived:
                raise HTTPException(404, "Prompt non disponibile")
            if preset.media_type != ("video" if operation in VIDEO_OUTPUTS else "image"):
                raise HTTPException(400, "Tipo di prompt non compatibile")
            prompt_id, version = preset.id, preset.version
            instruction = "\n\n".join(part for part in (preset.text, instruction) if part)
    input_type = "video" if operation in VIDEO_INPUTS else "image"
    input_hint = "un video disponibile" if input_type == "video" else "un'immagine disponibile"
    if asset and (asset.deleted or asset.media_type != input_type):
        raise HTTPException(400, f"Seleziona {input_hint}")
    capability = VIDEO_CAPABILITIES.get(operation)
    if capability and not any(capability in node["operations"] for node in current_nodes(database, COMFYUI_NODES).values()):
        message = "Nessun nodo ComfyUI configurato per l'upscale video" if operation == "video_upscale" else "Nessun nodo ComfyUI configurato per generare video"
        raise HTTPException(503, message)
    if operation != "create" and not asset:
        raise HTTPException(400, f"Seleziona {input_hint}")
    if operation == "create" and asset:
        raise HTTPException(400, "Create non usa immagini di ingresso")
    if operation == "video_extend":
        if not 1 <= (asset.duration_seconds or 0) <= 595:
            raise HTTPException(400, "Il video da estendere deve durare da 1 a 595 secondi")
        if payload.action == "normal":
            visited = set()
            while not instruction and source and source.operation == "video_upscale" and source.id not in visited:
                visited.add(source.id)
                parent = database.get(Asset, source.input_id) if source.input_id else None
                source = database.get(Job, parent.job_id) if parent and parent.job_id else None
            instruction = instruction or (source.instruction if source else "") or "Continue the same shot and motion."
            width, height = extension_dimensions(asset.width, asset.height)
            settings.update(video_width=width, video_height=height, seed=new_seed(settings.get("seed", 0)))
        elif "extension_context_frames" not in settings:
            template = None
    if operation not in UPSCALES and not instruction:
        raise HTTPException(400, "Scrivi un prompt")
    if operation in UPSCALES:
        instruction, addition, prompt_id, version = "", "", None, None
    if template is not None:
        import hashlib
        import json
        graph, snapshot = copy.deepcopy(template), settings
        seed_node, seed_key = seed_input(operation)
        graph[seed_node]["inputs"][seed_key] = settings["seed"]
        if asset:
            graph[INPUT_NODES[operation]]["inputs"][input_field(operation)] = "__STUDIO_INPUT__"
        digest = hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()
    else:
        graph, snapshot, digest = build(operation, settings, instruction)
    root = asset.id if asset and asset.kind == "original" else asset.root_id if asset else None
    job = Job(token=payload.token, operation=operation, input_id=asset.id if asset else None,
              root_id=root, prompt_id=prompt_id, prompt_version=version, instruction=instruction,
              addition=addition, settings=snapshot, workflow=graph, workflow_hash=digest)
    database.add(job)
    database.flush()
    return job


def claim(database, available=None):
    if current_settings(database).get("queue_paused"):
        return None
    active = database.execute(select(Job.comfy_node, Job.comfy_url).where(
        Job.status.in_(["submitting", "running", "needs_attention"]))).all()
    blocked = {identity or "default" for identity, _ in active}
    blocked_urls = {url for _, url in active if url}
    nodes = current_nodes(database, COMFYUI_NODES)
    eligible = {identity: node["operations"] | {operation for operation, capability in VIDEO_CAPABILITIES.items()
                                                if capability in node["operations"]}
                for identity, node in nodes.items()
                if identity not in blocked and node.get("url") not in blocked_urls
                and (available is None or identity in available)
                and (not isinstance(available, dict) or node.get("url") == available[identity])}
    if not eligible:
        return None
    operations = set().union(*eligible.values())
    job = database.scalar(select(Job).where(Job.status == "queued", Job.operation.in_(operations))
                          .order_by(Job.priority.desc(), Job.created).with_for_update(skip_locked=True).limit(1))
    if job:
        job.comfy_node = next(identity for identity, operations in eligible.items() if job.operation in operations)
        job.comfy_url = nodes[job.comfy_node].get("url")
        job.status, job.progress, job.updated = "submitting", "Preparazione", now()
    return job