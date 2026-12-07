import json
import os
from pathlib import Path
from urllib.parse import urlsplit

DATA = Path(os.getenv("DATA_DIR", "data")).resolve()
DATA.mkdir(parents=True, exist_ok=True)
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA / 'studio.db'}")
PRODUCTION = os.getenv("ENVIRONMENT", "development") == "production"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "studio-local-change-me" if not PRODUCTION else "")
SESSION_SECRET = os.getenv("SESSION_SECRET", "")
if not SESSION_SECRET and not PRODUCTION:
    secret_file = DATA / ".session-secret"
    if not secret_file.exists():
        import secrets
        descriptor = os.open(secret_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write(secrets.token_hex(32))
    SESSION_SECRET = secret_file.read_text()
if not ADMIN_PASSWORD or len(SESSION_SECRET) < 32:
    raise RuntimeError("Impostare ADMIN_PASSWORD e SESSION_SECRET (almeno 32 caratteri).")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true" if PRODUCTION else "false").lower() == "true"
COMFYUI_URL = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
OPERATIONS = frozenset({"create", "edit", "upscale", "img2video"})


def endpoint_url(value):
    value = value.strip().rstrip("/")
    parts = urlsplit(value)
    if (not value or any(char.isspace() or ord(char) < 32 for char in value)
            or "\\" in value or parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username is not None or parts.password is not None
            or "?" in value or "#" in value or parts.port == 0):
        raise ValueError("Usa un URL HTTP(S) senza credenziali, query o frammenti")
    return value


def comfy_nodes(raw):
    entries = json.loads(raw) if raw else [{"id": "default", "url": COMFYUI_URL, "operations": ["create", "edit", "upscale"]}]
    return parse_comfy_nodes(entries)


def parse_comfy_nodes(entries):
    if not isinstance(entries, list) or not entries:
        raise ValueError("COMFYUI_NODES deve essere una lista non vuota")
    nodes = {}
    urls = set()
    for entry in entries:
        identity, url, operations = entry["id"], endpoint_url(entry["url"]), entry["operations"]
        if (not isinstance(identity, str) or not identity or len(identity) > 64 or identity in nodes
                or url in urls or not isinstance(operations, list)
                or not operations or not set(operations) <= OPERATIONS):
            raise ValueError("Nodo non valido in COMFYUI_NODES")
        nodes[identity] = {"url": url, "operations": frozenset(operations)}
        urls.add(url)
    return nodes


COMFYUI_NODES = comfy_nodes(os.getenv("COMFYUI_NODES"))
OLLAMA_URL = os.getenv("OLLAMA_URL", "").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "").strip()
CLOTHING_TAGS_OLLAMA_URL = os.getenv("CLOTHING_TAGS_OLLAMA_URL", "").strip().rstrip("/")
CLOTHING_TAGS_MODEL = os.getenv("CLOTHING_TAGS_MODEL", "").strip()
CLOTHING_TAGS_ENABLED = bool(CLOTHING_TAGS_OLLAMA_URL and CLOTHING_TAGS_MODEL)
OLLAMA_SYSTEM_PROMPT = os.getenv("OLLAMA_SYSTEM_PROMPT", "Riscrivi la bozza come un prompt chiaro e concreto, preservandone lingua e intento.")
IMMICH_ML_URL = os.getenv("IMMICH_ML_URL", "").rstrip("/")
ML_PROTOCOL = os.getenv("IMMICH_ML_PROTOCOL", "pipeline")
CLIP_MODEL = os.getenv("CLIP_MODEL", "XLM-Roberta-Base-ViT-B-32__laion5b_s13b_b90k")
FACE_MODEL = os.getenv("FACE_MODEL", "buffalo_l")
MODEL_REVISION = os.getenv("ML_MODEL_REVISION", "configured-v1")
WORKFLOWS = Path(os.getenv("WORKFLOW_DIR") or Path(__file__).resolve().parent.parent.parent / "workflows")
MAX_UPLOAD = int(os.getenv("MAX_UPLOAD_MB", "19")) * 1024 * 1024
MAX_PIXELS = int(os.getenv("MAX_IMAGE_PIXELS", "25000000"))
MAX_OUTPUT_PIXELS = int(os.getenv("MAX_OUTPUT_IMAGE_PIXELS", "100000000"))
JOB_TIMEOUT = int(os.getenv("JOB_TIMEOUT_SECONDS", "1200"))
ML_TIMEOUT = int(os.getenv("ML_TIMEOUT_SECONDS", "120"))
DISK_RESERVE = int(os.getenv("DISK_RESERVE_MB", "256")) * 1024 * 1024
VIDEO_ASSET_FIELDS = {
    "video_model_high": ("129:95", "UNETLoader", "unet_name"),
    "video_model_low": ("129:96", "UNETLoader", "unet_name"),
    "video_lora_high": ("129:101", "LoraLoaderModelOnly", "lora_name"),
    "video_lora_low": ("129:102", "LoraLoaderModelOnly", "lora_name"),
    "video_text_encoder": ("129:84", "CLIPLoader", "clip_name"),
}
VIDEO_DEFAULTS = {
    "video_duration": 5, "video_width": 480, "video_height": 640, "video_fps": 16,
    "video_interpolation": True, "video_turbo": True, **dict.fromkeys(VIDEO_ASSET_FIELDS, ""),
}
DEFAULTS = {
    **VIDEO_DEFAULTS,
    "edit_resolution": 2.0,
    "generation_resolution": [768, 768], "upscale_factor": 3.5,
    "loras": [{"name": os.getenv("LORA_NAME", "FLUX2_KLEIN_UNLOCKED_V2.safetensors"), "weight": 0.8}],
    "quick_slots": {}, "active_slot": "0", "queue_paused": False,
}