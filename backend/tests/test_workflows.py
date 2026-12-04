import copy
import pytest
from app.config import DEFAULTS
from app.workflows import build, extension_dimensions, new_seed, validate_settings


@pytest.mark.parametrize("operation", ["create", "edit", "upscale"])
def test_workflow_contract(operation):
    settings = validate_settings(DEFAULTS)
    graph, snapshot, digest = build(operation, settings, "Un cielo sereno")
    assert len(digest) == 64
    assert "seed" in snapshot and "seed" not in settings
    if operation == "upscale":
        assert graph["1"]["inputs"]["image"] == "__STUDIO_INPUT__"
        assert snapshot["seed"] > 2**32
    else:
        assert graph["7"]["inputs"]["text"] == "Un cielo sereno"
        assert graph["12"]["inputs"]["model"] == ["20", 0]


def test_standard_edit_no_lora_and_order():
    settings = copy.deepcopy(DEFAULTS)
    settings.update(loras=[])
    graph, _, _ = build("edit", settings, "test")
    assert "20" not in graph
    settings["loras"] = [{"name": "first", "weight": 0.5}, {"name": "second", "weight": -1}]
    graph, _, _ = build("edit", settings, "test")
    last_id = graph["12"]["inputs"]["model"][0]
    assert last_id != "20"
    assert graph[last_id]["inputs"]["model"] == ["20", 0]
    assert graph[last_id]["inputs"]["lora_name"] == "second"


def test_validation_and_seed():
    for weight in [float("nan"), float("inf"), 5]:
        value = copy.deepcopy(DEFAULTS)
        value["loras"][0]["weight"] = weight
        with pytest.raises(ValueError):
            validate_settings(value)
    assert new_seed(42) != 42


@pytest.mark.parametrize("interpolate", [True, False])
def test_video_settings_control_wan_and_output(interpolate):
    settings = {**DEFAULTS, "video_duration": 7, "video_width": 640, "video_height": 384,
                "video_fps": 12, "video_interpolation": interpolate}
    graph, snapshot, _ = build("img2video", settings, "Slow camera pan")
    wan = graph["129:98"]["inputs"]
    assert (wan["width"], wan["height"]) == (640, 384)
    assert graph["129:161"]["inputs"]["value"] == 7
    assert graph["129:162"]["inputs"]["value"] == 12
    assert graph["168"]["inputs"]["fps"] == (24 if interpolate else 12)
    assert graph["168"]["inputs"]["images"] == (["165", 0] if interpolate else ["129:87", 0])
    assert ("166" in graph) is interpolate
    assert snapshot["video_interpolation"] is interpolate


@pytest.mark.parametrize(("key", "value"), [
    ("video_duration", 11), ("video_duration", 1.5), ("video_width", 481),
    ("video_height", 1040), ("video_fps", 15), ("video_interpolation", "false"),
])
def test_invalid_video_settings_are_rejected(key, value):
    with pytest.raises(ValueError, match="Video:"):
        validate_settings({**DEFAULTS, key: value})


@pytest.mark.parametrize("interpolate", [False, True])
def test_video_extension_reuses_wan_with_a_video_prefix(interpolate):
    original, _, _ = build("img2video", DEFAULTS, "Continue")
    graph, snapshot, _ = build("video_extend", {**DEFAULTS, "video_interpolation": interpolate}, "Continue")
    assert graph["97"] == {"class_type": "LoadVideo", "inputs": {"file": "__STUDIO_INPUT__"}}
    assert graph["167"]["inputs"]["video"] == ["97", 0]
    assert graph["129:98"]["inputs"]["start_image"] == ["167", 0]
    assert snapshot["extension_context_frames"] == 13
    assert graph["129:98"]["inputs"]["length"] == (97 if interpolate else 93)
    assert graph["129:131"]["inputs"]["value"] is False
    assert graph["169"]["inputs"]["pixels"] == ["167", 0]
    assert graph["170"]["inputs"] == {"destination": ["129:85", 0], "source": ["169", 0], "index": 0}
    assert graph["129:87"]["inputs"]["samples"] == ["170", 0]
    assert graph["168"]["inputs"]["fps"] == (32 if interpolate else 16)
    assert snapshot["video_interpolation"] is interpolate
    if interpolate:
        assert graph["165"]["inputs"]["images"] == ["129:87", 0]
    for node in ("129:90", "129:95", "129:96", "129:101", "129:102"):
        assert graph[node] == original[node]
    assert all(value[0] in graph for node in graph.values() for value in node["inputs"].values() if isinstance(value, list))


def test_extension_dimensions_scale_both_sides_together():
    assert extension_dimensions(480, 640) == (480, 640)
    assert extension_dimensions(960, 1280) == (768, 1024)
    assert extension_dimensions(1920, 1080) == (1024, 576)


def test_video_upscale_reuses_seedvr_without_interpolation():
    settings = {**DEFAULTS, "upscale_factor": 2.5}
    image, _, _ = build("upscale", settings, "")
    graph, _, _ = build("video_upscale", settings, "")
    assert graph["1"] == {"class_type": "LoadVideo", "inputs": {"file": "__STUDIO_INPUT__"}}
    assert graph["10"]["inputs"]["video"] == ["1", 0]
    assert graph["66:57"]["inputs"]["input"] == ["10", 0]
    assert graph["66:57"]["inputs"]["resize_type.multiplier"] == 2.5
    assert graph["11"]["inputs"] == {"images": ["66:59", 0], "audio": ["10", 1], "fps": ["10", 2]}
    assert graph["9"]["inputs"]["codec"] == "h264"
    for node in ("66:51", "66:52", "66:54"):
        assert graph[node] == image[node]
    assert all(value[0] in graph for node in graph.values() for value in node["inputs"].values() if isinstance(value, list))