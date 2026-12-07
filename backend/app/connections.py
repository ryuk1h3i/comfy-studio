from .config import CLOTHING_TAGS_MODEL, CLOTHING_TAGS_OLLAMA_URL, COMFYUI_NODES, OLLAMA_MODEL, OLLAMA_URL, parse_comfy_nodes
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
    hosts = prompt_hosts(database, fallback)
    return hosts[0] if hosts else {"url": "", "model": ""}


def ollama_profiles(database, fallback=None):
    saved = saved_connections(database)
    active = saved.get("active_ollama")
    if "ollama_hosts" not in saved:
        connection = {"url": OLLAMA_URL, "model": OLLAMA_MODEL} if fallback is None else fallback
        entries = [{"id": "default", **connection}] if connection["url"] else []
        active = "default" if all(connection.values()) else None
    else:
        entries = saved["ollama_hosts"]
    hosts = [{**entry, "roles": entry.get("roles") or (["prompt"] if "roles" not in entry and entry["id"] == active else []),
              "clothing_model": entry.get("clothing_model", "")} for entry in entries]
    if not saved.get("ollama_roles_configured", any("roles" in entry for entry in entries)) and CLOTHING_TAGS_OLLAMA_URL and CLOTHING_TAGS_MODEL:
        host = next((item for item in hosts if item["url"] == CLOTHING_TAGS_OLLAMA_URL), None)
        if host is None:
            identity = "clothing"
            while any(item["id"] == identity for item in hosts):
                identity += "-env"
            host = {"id": identity, "url": CLOTHING_TAGS_OLLAMA_URL, "model": "", "roles": []}
            hosts.append(host)
        host["roles"] = [*host["roles"], "clothing"]
        host["clothing_model"] = CLOTHING_TAGS_MODEL
    return hosts, active


def prompt_hosts(database, fallback=None):
    hosts, active = ollama_profiles(database, fallback)
    return [{"url": host["url"], "model": host["model"]} for host in sorted(hosts, key=lambda host: host["id"] != active)
            if "prompt" in host["roles"] and host["url"] and host["model"]]


def clothing_hosts(database):
    hosts, _ = ollama_profiles(database)
    result = {}
    for host in hosts:
        if "clothing" in host["roles"] and host["url"] and host["clothing_model"]:
            result.setdefault(host["url"], {"url": host["url"], "model": host["clothing_model"]})
    return list(result.values())