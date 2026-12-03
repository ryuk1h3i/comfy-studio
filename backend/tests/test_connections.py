import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app import ollama
from app.config import ADMIN_PASSWORD, endpoint_url
from app.connections import CONNECTIONS_ID, current_nodes, current_ollama
from app.db import Job, Settings, initialize, session
from app.jobs import claim, enqueue
from app.main import app
from app.schemas import JobInput


def test_saved_connections_are_ordered_and_separate_from_generation_settings():
    initialize()
    fallback = {"legacy": {"url": "http://legacy:8188", "operations": {"edit"}}}
    with session() as database:
        assert current_nodes(database, fallback) == fallback
        row = Settings(id=CONNECTIONS_ID, value={"comfy_nodes": [
            {"id": "fast", "url": "http://fast:8188/", "operations": ["edit", "img2video"]},
            {"id": "backup", "url": "http://backup:8188", "operations": ["edit"]},
        ], "ollama_hosts": [{"id": "llm", "url": "http://llm:11434", "model": "test"}], "active_ollama": None})
        database.add(row)
        database.flush()
        assert list(current_nodes(database)) == ["fast", "backup"]
        assert current_nodes(database)["fast"]["url"] == "http://fast:8188"
        assert current_ollama(database, {"url": "http://fallback:11434", "model": "llm"}) == {"url": "", "model": ""}
        row.value = {**row.value, "active_ollama": "llm"}
        assert current_ollama(database) == {"url": "http://llm:11434", "model": "test"}
        database.delete(row)


@pytest.mark.parametrize("value", ["file:///tmp/test", "http://user:pass@host", "http://host/?x=1", "http://host/#", "http://host:99999"])
def test_endpoint_url_rejects_non_endpoint_urls(value):
    with pytest.raises(ValueError):
        endpoint_url(value)


def test_connections_settings_discover_models_and_apply_to_jobs(monkeypatch):
    original_client = httpx.AsyncClient
    requests = []

    def upstream(request):
        requests.append((request.url.host, request.url.path))
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "second:latest"}, {"model": "first:latest"}]})
        return httpx.Response(200, json={"message": {"content": "Ready"}})

    monkeypatch.setattr(ollama.httpx, "AsyncClient", lambda **kwargs: original_client(**kwargs, transport=httpx.MockTransport(upstream)))
    url = "http://llm-settings:11434"
    payload = {"password": ADMIN_PASSWORD, "comfy_nodes": [
        {"id": "settings-fast", "url": "http://fast-settings:8188", "operations": ["create", "img2video"]},
        {"id": "settings-backup", "url": "http://backup-settings:8188", "operations": ["create"]},
    ], "ollama_hosts": [{"id": "llm", "url": url, "model": "first:latest"}], "active_ollama": "llm"}
    job_id = None
    with TestClient(app) as client:
        try:
            assert client.get("/api/settings/connections").status_code == 401
            login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
            assert client.post("/api/settings/ollama/models", json={"url": url, "password": ADMIN_PASSWORD}).status_code == 403
            client.headers["x-csrf-token"] = login.json()["csrf"]
            assert client.post("/api/settings/ollama/models", json={"url": url, "password": "wrong"}).status_code == 400
            assert client.post("/api/settings/ollama/models", json={"url": "file:///tmp/test", "password": ADMIN_PASSWORD}).status_code == 400
            assert not requests
            assert client.post("/api/settings/ollama/models", json={"url": url, "password": ADMIN_PASSWORD}).json() == {"models": ["first:latest", "second:latest"]}
            saved = client.put("/api/settings/connections", json=payload)
            assert saved.status_code == 200 and "password" not in saved.json()
            assert client.get("/api/settings/connections").json() == saved.json()
            assert client.get("/api/session").json()["img2video"] is True
            assert client.get("/api/session").json()["prompt_assistant"] is True
            assert client.post("/api/prompts/assist", json={"text": "Draft"}).json() == {"text": "Ready"}
            assert requests == [("llm-settings", "/api/tags"), ("llm-settings", "/api/chat")]
            with session() as database:
                job = enqueue(database, JobInput(token=uuid.uuid4().hex, instruction="A landscape"))
                job_id = job.id
                job.priority = 100
                assert claim(database, {"settings-fast": "http://old-settings:8188"}) is None
                claimed = claim(database, {entry["id"]: entry["url"] for entry in payload["comfy_nodes"]})
                assert claimed.id == job_id and claimed.comfy_url == "http://fast-settings:8188"
            payload["comfy_nodes"][0]["url"] = "http://changed-settings:8188"
            assert client.put("/api/settings/connections", json=payload).status_code == 409
        finally:
            with session() as database:
                row = database.get(Settings, CONNECTIONS_ID)
                if row:
                    database.delete(row)
                if job_id:
                    database.delete(database.get(Job, job_id))