import uuid
import pytest
from fastapi import HTTPException
from app.config import DEFAULTS
from app.db import Asset, Job, Prompt, initialize, session
from app.jobs import claim, enqueue
from app.schemas import JobInput


def test_repeat_zero_loras_and_variation_lineage():
    initialize()
    with session() as database:
        source = enqueue(database, JobInput(token=uuid.uuid4().hex, instruction="A landscape", settings={"loras": []}))
        source.status = "succeeded"
        output = Asset(kind="edit", name="test.png", checksum="x", width=32, height=32, mime="image/png", extension="png", job_id=source.id)
        database.add(output)
        database.flush()
        repeated = enqueue(database, JobInput(token=uuid.uuid4().hex, input_id=output.id, action="repeat"))
        assert repeated.input_id is None and repeated.operation == "create"
        assert repeated.settings["seed"] != source.settings["seed"]
        assert repeated.instruction == source.instruction and "20" not in repeated.workflow
        variation = enqueue(database, JobInput(token=uuid.uuid4().hex, input_id=output.id, action="vary", instruction="Night"))
        assert variation.instruction == "Night" and variation.input_id == output.id
        assert variation.root_id is None and variation.operation == "edit"


def test_claim_uses_next_idle_comfy_node(monkeypatch):
    monkeypatch.setattr("app.jobs.COMFYUI_NODES", {
        "fast": {"operations": {"create"}}, "backup": {"operations": {"create"}},
    })
    initialize()
    with session() as database:
        first = enqueue(database, JobInput(token=uuid.uuid4().hex, instruction="First"))
        second = enqueue(database, JobInput(token=uuid.uuid4().hex, instruction="Second"))
        first.priority = 10
        second.priority = 9
        assert claim(database, {"fast", "backup"}).comfy_node == "fast"
        assert claim(database, {"fast", "backup"}).id == second.id
        assert second.comfy_node == "backup"
        assert claim(database, {"fast", "backup"}) is None
        first.status = "needs_attention"
        second.status = "succeeded"
        third = enqueue(database, JobInput(token=uuid.uuid4().hex, instruction="Third"))
        third.priority = 9
        assert claim(database, {"fast"}) is None
        assert claim(database, {"fast", "backup"}).id == third.id


def test_video_job_loads_wan_workflow_and_uses_compatible_node(monkeypatch):
    monkeypatch.setattr("app.jobs.COMFYUI_NODES", {"flux": {"operations": {"edit"}}, "wan": {"operations": {"img2video"}}})
    initialize()
    with session() as database:
        source = Asset(kind="original", name="photo.png", checksum="video-source", width=480, height=640, mime="image/png", extension="png")
        preset = Prompt(title="Video", text="Slow camera pan", media_type="video")
        database.add_all([source, preset])
        database.flush()
        job = enqueue(database, JobInput(token=uuid.uuid4().hex, operation="img2video", input_id=source.id, prompt_id=preset.id, settings={"seed": 74}))
        assert job.root_id == source.id
        assert job.workflow["97"]["inputs"]["image"] == "__STUDIO_INPUT__"
        assert job.workflow["129:93"]["inputs"]["text"] == preset.text
        assert job.workflow["129:86"]["inputs"]["noise_seed"] == 74
        assert job.workflow["108"]["inputs"]["format.codec"] == "h264"
        photo = claim(database, {"flux"})
        assert photo is None or photo.operation == "edit"
        assert job.status == "queued"
        assert claim(database, {"wan"}).comfy_node == "wan"


def test_video_extension_accepts_video_and_keeps_parent_on_repeat(monkeypatch):
    monkeypatch.setattr("app.jobs.COMFYUI_NODES", {"images": {"operations": {"create"}}, "extend-wan": {"operations": {"img2video"}}})
    initialize()
    with session() as database:
        photo = Asset(kind="original", name="start.png", checksum="extend-image", width=480, height=640, mime="image/png", extension="png")
        database.add(photo)
        database.flush()
        parent = enqueue(database, JobInput(token=uuid.uuid4().hex, operation="img2video", input_id=photo.id, instruction="Camera moves forward"))
        parent.status = "succeeded"
        source = Asset(kind="edit", name="start.mp4", checksum="extend-video", width=480, height=640,
                       mime="video/mp4", extension="mp4", media_type="video", duration_seconds=5, job_id=parent.id, root_id=photo.id)
        database.add(source)
        database.flush()
        with pytest.raises(HTTPException, match="video disponibile"):
            enqueue(database, JobInput(token=uuid.uuid4().hex, operation="video_extend", input_id=photo.id))
        job = enqueue(database, JobInput(token=uuid.uuid4().hex, operation="video_extend", input_id=source.id))
        assert job.instruction == parent.instruction
        assert job.input_id == source.id and job.root_id == photo.id
        claim(database, {"images"})
        assert job.status == "queued"
        assert claim(database, {"extend-wan"}).id == job.id
        job.workflow["97"]["inputs"]["file"] = "uploaded-context.mp4"
        output = Asset(kind="edit", name="extended.mp4", checksum="extended-video", width=480, height=640,
                       mime="video/mp4", extension="mp4", media_type="video", duration_seconds=10, job_id=job.id, root_id=photo.id)
        database.add(output)
        database.flush()
        repeated = enqueue(database, JobInput(token=uuid.uuid4().hex, input_id=output.id, action="repeat"))
        assert repeated.operation == "video_extend" and repeated.input_id == source.id
        assert repeated.workflow["97"]["inputs"]["file"] == "__STUDIO_INPUT__"
        job.settings = {key: value for key, value in job.settings.items() if key != "extension_context_frames"}
        job.workflow = {key: value for key, value in job.workflow.items() if key != "170"}
        upgraded = enqueue(database, JobInput(token=uuid.uuid4().hex, input_id=output.id, action="repeat"))
        assert upgraded.settings["extension_context_frames"] == 13
        assert upgraded.workflow["170"]["class_type"] == "ReplaceVideoLatentFrames"
        chained = enqueue(database, JobInput(token=uuid.uuid4().hex, operation="video_extend", input_id=output.id))
        assert chained.input_id == output.id


def test_video_upscale_routes_to_seedvr_and_keeps_prompt_for_later_extension(monkeypatch):
    monkeypatch.setattr("app.jobs.COMFYUI_NODES", {"upscale-wan": {"operations": {"img2video"}}, "seedvr-video": {"operations": {"upscale"}}})
    initialize()
    with session() as database:
        photo = Asset(kind="original", name="start.png", checksum="upscale-image", width=480, height=640, mime="image/png", extension="png")
        database.add(photo)
        database.flush()
        parent = enqueue(database, JobInput(token=uuid.uuid4().hex, operation="img2video", input_id=photo.id, instruction="Camera moves forward"))
        parent.status = "succeeded"
        source = Asset(kind="edit", name="start.mp4", checksum="upscale-source", width=480, height=640,
                       mime="video/mp4", extension="mp4", media_type="video", duration_seconds=5, job_id=parent.id, root_id=photo.id)
        database.add(source)
        database.flush()
        with pytest.raises(HTTPException, match="video disponibile"):
            enqueue(database, JobInput(token=uuid.uuid4().hex, operation="video_upscale", input_id=photo.id))
        job = enqueue(database, JobInput(token=uuid.uuid4().hex, operation="video_upscale", input_id=source.id))
        job.priority = 100
        assert job.instruction == "" and job.settings["upscale_factor"] == 2
        assert job.input_id == source.id and job.root_id == photo.id
        claim(database, {"upscale-wan"})
        assert job.status == "queued"
        assert claim(database, {"seedvr-video"}).id == job.id
        output = Asset(kind="edit", name="upscaled.mp4", checksum="upscaled-output", width=960, height=1280,
                       mime="video/mp4", extension="mp4", media_type="video", duration_seconds=5, job_id=job.id, root_id=photo.id)
        database.add(output)
        database.flush()
        repeated = enqueue(database, JobInput(token=uuid.uuid4().hex, input_id=output.id, action="repeat"))
        assert repeated.operation == "video_upscale" and repeated.input_id == source.id
        extended = enqueue(database, JobInput(token=uuid.uuid4().hex, operation="video_extend", input_id=output.id))
        assert extended.instruction == parent.instruction