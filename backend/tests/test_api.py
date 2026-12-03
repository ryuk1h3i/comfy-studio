import io
import uuid
from fastapi.testclient import TestClient
from PIL import Image
from app.config import ADMIN_PASSWORD
from app.main import app
from app import ollama
from app.db import Asset, session
from app.storage import atomic_write, location


def test_prompt_assistant_returns_draft_without_saving(monkeypatch):
    import json
    import httpx

    original_client = httpx.AsyncClient
    marker = uuid.uuid4().hex

    def handler(request):
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        assert payload["model"] == "test-model" and payload["stream"] is False
        assert payload["messages"][1] == {"role": "user", "content": marker}
        assert "video da immagine" in payload["messages"][0]["content"]
        return httpx.Response(200, json={"message": {"content": f" {marker} migliorato "}})

    monkeypatch.setattr(ollama, "OLLAMA_URL", "http://remote-ollama:11434")
    monkeypatch.setattr(ollama, "OLLAMA_MODEL", "test-model")
    monkeypatch.setattr(ollama.httpx, "AsyncClient", lambda **kwargs: original_client(**kwargs, transport=httpx.MockTransport(handler)))
    payload = {"text": marker, "media_type": "video"}
    with TestClient(app) as client:
        assert client.post("/api/prompts/assist", json=payload).status_code == 401
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        assert client.post("/api/prompts/assist", json=payload).status_code == 403
        client.headers["x-csrf-token"] = login.json()["csrf"]
        assert client.get("/api/session").json()["prompt_assistant"] is True
        assert client.post("/api/prompts/assist", json=payload).json() == {"text": f"{marker} migliorato"}
        assert client.get("/api/prompts", params={"media_type": "video", "q": marker}).json()["items"] == []


def test_prompt_library_keeps_photo_and_video_separate():
    marker = uuid.uuid4().hex
    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        client.headers["x-csrf-token"] = login.json()["csrf"]
        photo = client.post("/api/prompts", json={"title": marker, "text": "Still"}).json()
        video = client.post("/api/prompts", json={"title": marker, "text": "Motion", "media_type": "video"}).json()
        assert [row["id"] for row in client.get("/api/prompts", params={"q": marker}).json()["items"]] == [photo["id"]]
        assert [row["id"] for row in client.get("/api/prompts", params={"q": marker, "media_type": "video"}).json()["items"]] == [video["id"]]


def test_video_player_range_requires_session():
    with TestClient(app) as client:
        with session() as database:
            video = Asset(kind="edit", media_type="video", name="clip.mp4", checksum="range-test", width=48, height=64,
                          mime="video/mp4", extension="mp4", analysis="skipped")
            database.add(video)
            database.flush()
            atomic_write(location(video), b"0123456789")
            path = f"/api/assets/{video.id}/file/original"
        headers = {"Range": "bytes=2-5"}
        assert client.get(path, headers=headers).status_code == 401
        client.post("/api/login", json={"password": ADMIN_PASSWORD})
        partial = client.get(path, headers=headers)
        assert partial.status_code == 206 and partial.content == b"2345"
        assert partial.headers["content-type"] == "video/mp4"
        assert partial.headers["content-range"] == "bytes 2-5/10"


def test_video_poster_analysis_and_people_filters(monkeypatch):
    import asyncio
    from app import ml
    from app.db import Face, Person, Tag
    from app.storage import store

    marker = uuid.uuid4().hex
    embedding = [1.0] + [0.0] * 31
    box = {"x1": 0, "y1": 0, "x2": 16, "y2": 16}
    frame = io.BytesIO()
    Image.new("RGB", (48, 64), "blue").save(frame, "WEBP")
    poster = frame.getvalue()

    async def predict(*, image=None, faces=False, query=None):
        if query is not None:
            return embedding, [], {}
        assert image == poster and faces is True
        return embedding, [{"boundingBox": box, "embedding": embedding}], {"imageWidth": 48, "imageHeight": 64}

    monkeypatch.setattr(ml, "predict", predict)
    monkeypatch.setattr("app.main.IMMICH_ML_URL", "http://test-ml")
    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        client.headers["x-csrf-token"] = login.json()["csrf"]
        with session() as database:
            photo = store(database, poster, f"known-{marker}.webp")
            known = Person(name=f"known-{marker}")
            video = Asset(kind="edit", media_type="video", name=f"clip-{marker}.mp4", checksum=marker,
                          width=48, height=64, mime="video/mp4", extension="mp4", analysis="skipped")
            tag = Tag(name=marker, description=marker, threshold=0.9)
            database.add_all([known, video, tag])
            database.flush()
            database.add(Face(asset_id=photo.id, person_id=known.id, box=box, embedding=embedding, model=ml.FACE_VERSION, locked=True))
            atomic_write(location(video, "preview"), poster)
            video_id, known_id, tag_id = video.id, known.id, tag.id

        path = f"/api/assets/{video_id}"
        assert client.post("/api/assets/reanalyze").status_code == 200
        assert client.get(path).json()["analysis"] == "pending"
        asyncio.run(ml.analyze(video_id))
        detail = client.get(path).json()
        assert detail["analysis"] == "done"
        face, = detail["faces"]
        assert face["person_id"] == known_id and not face["locked"]
        assert next(row for row in detail["tags"] if row["id"] == tag_id)["state"] == "suggested"
        assert client.put(f"{path}/tags/{tag_id}", json={"state": "manual"}).status_code == 200
        assert client.patch(f"/api/faces/{face['id']}", json={"new_person": f"corrected-{marker}"}).status_code == 200
        assert client.patch(path, json={"reanalyze": True}).json()["analysis"] == "pending"
        asyncio.run(ml.analyze(video_id))
        corrected, = client.get(path).json()["faces"]
        assert corrected["id"] == face["id"] and corrected["locked"] and corrected["person_id"] != known_id
        results = client.get("/api/assets", params={"kind": "all", "media_type": "video", "tag_id": tag_id, "person_id": corrected["person_id"]})
        assert [row["id"] for row in results.json()["items"]] == [video_id]


def test_prompt_search_matches_partial_words_in_title_text_and_category():
    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        client.headers["x-csrf-token"] = login.json()["csrf"]
        marker = uuid.uuid4().hex
        response = client.post("/api/prompts", json={
            "title": f"Fotografia{marker}", "text": f"Illuminazione{marker}",
            "category": f"Paesaggio{marker}",
        })
        assert response.status_code == 200
        identity = response.json()["id"]
        for query in (f"GRAFIA{marker}", f"minazione{marker}", f"saggio{marker}"):
            result = client.get("/api/prompts", params={"q": query})
            assert result.status_code == 200
            assert [item["id"] for item in result.json()["items"]] == [identity]
        assert client.get("/api/prompts", params={"q": f"missing{marker}"}).json()["items"] == []


def test_prompt_search_treats_wildcards_as_literal_characters():
    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        client.headers["x-csrf-token"] = login.json()["csrf"]
        marker = uuid.uuid4().hex
        literal = client.post("/api/prompts", json={"title": f"{marker}%_photo", "text": "Literal"}).json()
        client.post("/api/prompts", json={"title": f"{marker}XXphoto", "text": "Not a literal match"})
        result = client.get("/api/prompts", params={"q": f"{marker}%_"})
        assert result.status_code == 200
        assert [item["id"] for item in result.json()["items"]] == [literal["id"]]


def test_bulk_prompts_are_validated_and_versioned():
    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        client.headers["x-csrf-token"] = login.json()["csrf"]
        response = client.post("/api/prompts/bulk", json={"items": [{"title": "Bulk uno", "text": "Prima istruzione"}, {"title": "Bulk due", "text": "Seconda istruzione"}]})
        assert response.status_code == 200
        assert len(response.json()["items"]) == 2
        for item in response.json()["items"]:
            detail = client.get(f"/api/prompts/{item['id']}").json()
            assert detail["versions"][0]["text"] == item["text"]
        invalid = client.post("/api/prompts/bulk", json={"items": [{"title": "Valid", "text": "valid"}, {"title": "Invalid", "text": ""}]})
        assert invalid.status_code == 422
        assert client.post("/api/prompts/bulk", json={"items": []}).status_code == 422
        client.headers.pop("x-csrf-token")
        assert client.post("/api/prompts/bulk", json={"items": [{"title": "Uno", "text": "Test"}]}).status_code == 403


def test_prompt_list_shows_latest_available_thumbnail():
    from datetime import timedelta
    from app.db import Job, now, session
    from app.storage import store

    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        client.headers["x-csrf-token"] = login.json()["csrf"]
        title = f"Thumbnail-{uuid.uuid4().hex}"
        preset = client.post("/api/prompts", json={"title": title, "text": "A landscape"}).json()

        def listed_prompt():
            return client.get("/api/prompts", params={"q": title}).json()["items"][0]

        assert listed_prompt()["latest_thumb"] is None
        job = client.post("/api/jobs", json={"token": uuid.uuid4().hex, "operation": "create", "prompt_id": preset["id"]}).json()
        image = io.BytesIO()
        Image.new("RGB", (32, 24), "green").save(image, "PNG")
        with session() as database:
            row = database.get(Job, job["id"])
            older = store(database, image.getvalue(), "older.png", "edit", row, f"{row.id}:0")
            older.created = now() - timedelta(minutes=1)
            latest = store(database, image.getvalue(), "latest.png", "edit", row, f"{row.id}:1")
        assert listed_prompt()["latest_thumb"] == f"/api/assets/{latest.id}/file/thumb"
        assert client.get(listed_prompt()["latest_thumb"]).status_code == 200
        client.patch(f"/api/assets/{latest.id}", json={"deleted": True})
        assert listed_prompt()["latest_thumb"] == f"/api/assets/{older.id}/file/thumb"
        client.patch(f"/api/assets/{older.id}", json={"deleted": True})
        assert listed_prompt()["latest_thumb"] is None


def test_reanalyze_resets_previous_failure():
    from app.db import Asset, session

    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        client.headers["x-csrf-token"] = login.json()["csrf"]
        image = io.BytesIO()
        Image.new("RGB", (32, 24), "green").save(image, "PNG")
        asset = client.post("/api/assets", files={"file": ("analysis.png", image.getvalue(), "image/png")}).json()
        with session() as database:
            row = database.get(Asset, asset["id"])
            row.analysis = "failed"
            row.analysis_attempts = 5
            row.analysis_after = 9999999999
            row.analysis_error = "Previous ML error"
        response = client.patch(f"/api/assets/{asset['id']}", json={"reanalyze": True})
        assert response.status_code == 200
        assert response.json()["analysis"] == "pending"
        assert response.json()["analysis_error"] == ""
        with session() as database:
            row = database.get(Asset, asset["id"])
            assert row.analysis_attempts == 0
            assert row.analysis_after == 0


def test_job_results_and_duration():
    from datetime import timedelta
    from app.db import Job, JobTiming, now, session
    from app.storage import store

    with TestClient(app) as client:
        login = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        client.headers["x-csrf-token"] = login.json()["csrf"]
        job = client.post("/api/jobs", json={"token": uuid.uuid4().hex, "instruction": "Result test"}).json()
        image = io.BytesIO()
        Image.new("RGB", (32, 24), "yellow").save(image, "PNG")
        with session() as database:
            row = database.get(Job, job["id"])
            row.status = "succeeded"
            started = now() - timedelta(seconds=125)
            database.add(JobTiming(job_id=row.id, started=started, finished=started + timedelta(seconds=125)))
            asset = store(database, image.getvalue(), "generated.png", "edit", row, f"{row.id}:0")
        listed = next(item for item in client.get("/api/jobs").json() if item["id"] == job["id"])
        assert listed["duration_seconds"] == 125
        assert listed["outputs"] == [{"id": asset.id, "name": "generated.png", "thumb": f"/api/assets/{asset.id}/file/thumb"}]
        client.patch(f"/api/assets/{asset.id}", json={"deleted": True})
        listed = next(item for item in client.get("/api/jobs").json() if item["id"] == job["id"])
        assert listed["outputs"] == []


def test_end_to_end_archive_queue_and_snapshot():
    with TestClient(app) as client:
        assert client.get("/api/settings").status_code == 401
        result = client.post("/api/login", json={"password": ADMIN_PASSWORD})
        assert result.status_code == 200
        client.headers["x-csrf-token"] = result.json()["csrf"]
        preset = client.post("/api/prompts", json={"title": "Cielo", "text": "Cielo sereno"}).json()
        image = io.BytesIO()
        Image.new("RGB", (32, 24), "green").save(image, "PNG")
        original = client.post("/api/assets", files={"file": ("photo.png", image.getvalue(), "image/png")}).json()
        payload = {"token": uuid.uuid4().hex, "operation": "edit", "input_id": original["id"], "prompt_id": preset["id"], "instruction": "Senza nuvole"}
        first = client.post("/api/jobs", json=payload)
        assert first.status_code == 200, first.text
        job = first.json()
        assert job["root_id"] == original["id"]
        assert job["instruction"] == "Cielo sereno\n\nSenza nuvole"
        assert client.post("/api/jobs", json=payload).json()["id"] == job["id"]
        assert client.put(f"/api/prompts/{preset['id']}", json={"title": "Cielo", "text": "Pioggia", "version": 1}).status_code == 200
        assert client.put(f"/api/prompts/{preset['id']}", json={"title": "Cielo", "text": "stale", "version": 1}).status_code == 409
        assert next(row for row in client.get("/api/jobs").json() if row["id"] == job["id"])["instruction"] == job["instruction"]
        assert client.get(f"/api/assets/{original['id']}/file/preview").status_code == 200
        tag_response = client.post("/api/tags", json={"name": f"Mare-{uuid.uuid4().hex[:6]}", "description": "Una fotografia del mare", "threshold": 0.3})
        assert tag_response.status_code == 200
        tag = tag_response.json()
        assert client.get("/api/tags").status_code == 200
        assert client.put(f"/api/assets/{original['id']}/tags/{tag['id']}", json={"state": "manual"}).status_code == 200
        details = client.get(f"/api/assets/{original['id']}")
        assert details.status_code == 200, details.text
        assert details.json()["tags"][0]["state"] == "manual"
        assert client.get(f"/api/assets?tag_id={tag['id']}").json()["items"][0]["id"] == original["id"]
        assert client.get("/api/people").status_code == 200
        assert client.patch(f"/api/jobs/{job['id']}", json={"action": "cancel"}).status_code == 200
        assert client.post("/api/jobs", json={"token": uuid.uuid4().hex, "operation": "create", "instruction": "Test"}).json()["root_id"] is None
        assert client.post("/api/assets", files={"file": ("fake.png", b"broken", "image/png")}).status_code == 400
        client.headers.pop("x-csrf-token")
        assert client.post("/api/jobs", json=payload).status_code == 403