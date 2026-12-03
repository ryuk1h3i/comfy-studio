from .config import COMFYUI_NODES, OLLAMA_MODEL, OLLAMA_URL, parse_comfy_nodes
from .db import Settings


CONNECTIONS_ID = 2


def node_list(nodes):
    return [{"id": identity, "url": node["url"], "operations": sorted(node["operations"])}
            for identity, node in nodes.items()]


def saved_connections(database):
    row = database.get(Settings, CONNECTIONS_ID)
    return row.value if row else {}


def current_nodes(database, fallback=None):
    entries = saved_connections(database).get("comfy_nodes")
    return parse_comfy_nodes(entries) if entries is not None else (COMFYUI_NODES if fallback is None else fallback)


def current_ollama(database, fallback=None):
    saved = saved_connections(database)
    if "ollama_hosts" in saved:
        active = next((host for host in saved["ollama_hosts"] if host["id"] == saved.get("active_ollama")), None)
        return {key: active[key] if active else "" for key in ("url", "model")}
    return {"url": OLLAMA_URL, "model": OLLAMA_MODEL} if fallback is None else fallback


def ollama_profiles(database):
    saved = saved_connections(database)
    if "ollama_hosts" in saved:
        return saved["ollama_hosts"], saved.get("active_ollama")
    connection = current_ollama(database)
    if not any(connection.values()):
        return [], None
    return [{"id": "default", **connection}], "default" if all(connection.values()) else None