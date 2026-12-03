import io
import json
from types import SimpleNamespace
from PIL import Image
import pytest
from app.db import initialize, session, Asset, Job
from app.storage import store, location, store_video


def test_storage_and_dedup():
    initialize()
    output = io.BytesIO()
    Image.new("RGBA", (20, 10), (200, 20, 30, 128)).save(output, "PNG")
    with session() as database:
        first = store(database, output.getvalue(), "../test.png")
        second = store(database, output.getvalue(), "second.png")
        assert first.id == second.id
        assert first.name == "test.png"
        assert location(first).read_bytes() == output.getvalue()
        assert Image.open(location(first, "thumb")).size == (20, 10)
    with session() as database:
        with pytest.raises(Exception):
            store(database, b"not an image", "fake.png")


def test_outputs_have_separate_pixel_limit(monkeypatch):
    import app.storage as storage
    monkeypatch.setattr(storage, "MAX_PIXELS", 100)
    output = io.BytesIO()
    Image.new("RGB", (40, 20), "red").save(output, "PNG")
    with session() as database:
        with pytest.raises(ValueError):
            store(database, output.getvalue(), "oversize.png")
        asset = store(database, output.getvalue(), "upscale.png", kind="edit")
        assert asset.width == 40


def test_video_keeps_lineage_and_queues_poster_analysis(monkeypatch):
    initialize()
    frame = io.BytesIO()
    Image.new("RGB", (48, 64), "blue").save(frame, "PNG")
    calls = []

    def run(arguments, **_):
        calls.append(arguments[0])
        if arguments[0] == "ffprobe":
            return SimpleNamespace(stdout=json.dumps({"streams": [{"width": 48, "height": 64, "codec_name": "h264"}], "format": {"duration": "5.4"}}).encode())
        return SimpleNamespace(stdout=frame.getvalue())

    monkeypatch.setattr("app.storage.subprocess.run", run)
    with session() as database:
        source = store(database, frame.getvalue(), "photo.png")
        job = Job(token="video-storage-test", operation="img2video", input_id=source.id, root_id=source.id, settings={}, workflow={}, workflow_hash="")
        database.add(job)
        database.flush()
        video = store_video(database, b"mock MP4 content", "clip.mp4", job, f"{job.id}:0")
        assert video.media_type == "video" and video.mime == "video/mp4"
        assert video.duration_seconds == 5.4 and video.analysis == "pending"
        assert video.input_id == video.root_id == source.id
        assert location(video).read_bytes() == b"mock MP4 content"
        assert Image.open(location(video, "preview")).size == (48, 64)
        assert Image.open(location(video, "thumb")).size == (48, 64)
    assert calls == ["ffprobe", "ffmpeg"]