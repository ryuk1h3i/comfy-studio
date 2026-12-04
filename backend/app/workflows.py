import copy
import hashlib
import json
import math
import secrets

from .config import VIDEO_DEFAULTS, WORKFLOWS

TEMPLATES = {
    "create": "flux2-klein-9b-q4-create-api.json",
    "edit": "flux2-klein-9b-q4-edit-api.json",
    "upscale": "seedvr2-upscale-api.json",
    "img2video": "wan2.2-14b-i2v-api.json",
}
INPUT_NODES = {"edit": "4", "upscale": "1", "img2video": "97"}
SEED_INPUTS = {"upscale": ("66:54", "seed"), "img2video": ("129:86", "noise_seed")}
OUTPUT_NODES = {"create": "19", "edit": "19", "upscale": "9", "img2video": "108"}
EXTEND_FPS = 16
EXTEND_CONTEXT = 9
EXTEND_ANCHORED_CONTEXT = 13
EXTEND_FRAMES = 5 * EXTEND_FPS
INPUT_NODES["video_extend"] = "97"
SEED_INPUTS["video_extend"] = SEED_INPUTS["img2video"]
OUTPUT_NODES["video_extend"] = OUTPUT_NODES["img2video"]
INPUT_NODES["video_upscale"] = INPUT_NODES["upscale"]
SEED_INPUTS["video_upscale"] = SEED_INPUTS["upscale"]
OUTPUT_NODES["video_upscale"] = OUTPUT_NODES["upscale"]
VIDEO_INPUTS = frozenset({"video_extend", "video_upscale"})
VIDEO_OUTPUTS = VIDEO_INPUTS | {"img2video"}


def input_field(operation):
    return "file" if operation in VIDEO_INPUTS else "image"


def extension_dimensions(width, height):
    scale = min(1, 1024 / max(width, height))
    return tuple(max(256, round(side * scale / 16) * 16) for side in (width, height))


def seed_input(operation):
    return SEED_INPUTS.get(operation, ("13", "noise_seed"))


def validate_settings(value):
    result = copy.deepcopy({**VIDEO_DEFAULTS, **value})
    validate_video(result)
    if not 0.1 <= float(result["edit_resolution"]) <= 4 or not 1 <= float(result["upscale_factor"]) <= 4:
        raise ValueError("Edit: 0.1-4 MP; upscale: 1-4x")
    dimensions = result["generation_resolution"]
    if len(dimensions) != 2 or any(type(side) is not int or not 256 <= side <= 2048 or side % 16 for side in dimensions):
        raise ValueError("Dimensioni: 256-2048, multipli di 16")
    if len(result["loras"]) > 10:
        raise ValueError("Massimo 10 LoRA")
    for item in result["loras"]:
        name, weight = item["name"], float(item["weight"])
        if not name.strip() or len(name) > 180 or any(ord(char) < 32 or char == "|" for char in name):
            raise ValueError("Nome LoRA non valido")
        if not math.isfinite(weight) or not -4 <= weight <= 4:
            raise ValueError("Peso LoRA: da -4 a 4")
        item["weight"] = weight
    if "seed" in result and (type(result["seed"]) is not int or not 0 <= result["seed"] < 2**63):
        raise ValueError("Seed non valido")
    if result.get("active_slot", "0") not in {str(number) for number in range(6)}:
        raise ValueError("Slot non valido")
    if any(key not in {str(number) for number in range(1, 6)} for key in result.get("quick_slots", {})):
        raise ValueError("Slot non valido")
    return result


def validate_video(settings):
    duration, width, height, fps = (settings[key] for key in ("video_duration", "video_width", "video_height", "video_fps"))
    if type(duration) is not int or not 1 <= duration <= 10:
        raise ValueError("Video: durata da 1 a 10 secondi interi")
    if any(type(side) is not int or not 256 <= side <= 1024 or side % 16 for side in (width, height)):
        raise ValueError("Video: lati da 256 a 1024 pixel, multipli di 16")
    if type(fps) is not int or fps not in {8, 12, 16, 20, 24}:
        raise ValueError("Video: scegli 8, 12, 16, 20 o 24 FPS")
    if type(settings["video_interpolation"]) is not bool:
        raise ValueError("Video: interpolazione non valida")


def new_seed(previous):
    return (int(previous) + 1 + secrets.randbelow(2**32 - 1)) % 2**32


def build(operation, settings, instruction, template=None):
    if operation == "video_upscale":
        prompt, settings, _ = build("upscale", settings, instruction, template)
        prompt["1"] = {"class_type": "LoadVideo", "inputs": {"file": "__STUDIO_INPUT__"}}
        prompt["10"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["1", 0]}}
        prompt["66:57"]["inputs"]["input"] = ["10", 0]
        del prompt["66:50"]
        for node_id in ("66:48", "66:55"):
            prompt[node_id]["inputs"].update(temporal_size=32, temporal_overlap=8)
        prompt["11"] = {"class_type": "CreateVideo", "inputs": {
            "images": ["66:59", 0], "audio": ["10", 1], "fps": ["10", 2],
        }}
        prompt["9"] = {"class_type": "SaveVideo", "inputs": {
            "video": ["11", 0], "filename_prefix": "video/Studio-SeedVR2", "format": "mp4", "codec": "h264",
        }}
        return prompt, settings, hashlib.sha256(json.dumps(prompt, sort_keys=True).encode()).hexdigest()
    if operation == "video_extend":
        prompt, settings, _ = build("img2video", {
            **settings, "video_duration": 5, "video_fps": EXTEND_FPS,
        }, instruction, template)
        prompt["97"] = {"class_type": "LoadVideo", "inputs": {"file": "__STUDIO_INPUT__"}}
        prompt["167"] = {"class_type": "GetVideoComponents", "inputs": {"video": ["97", 0]}}
        settings["extension_context_frames"] = EXTEND_ANCHORED_CONTEXT
        length = EXTEND_ANCHORED_CONTEXT + EXTEND_FRAMES
        if settings["video_interpolation"]:
            prompt["165"]["inputs"]["images"] = ["129:87", 0]
            del prompt["129:94"]
            length += 4
        prompt["129:98"]["inputs"].update(start_image=["167", 0], length=length)
        prompt["129:131"]["inputs"]["value"] = False
        prompt["169"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["167", 0], "vae": ["129:90", 0]}}
        prompt["170"] = {"class_type": "ReplaceVideoLatentFrames", "inputs": {
            "destination": ["129:85", 0], "source": ["169", 0], "index": 0,
        }}
        prompt["129:87"]["inputs"]["samples"] = ["170", 0]
        for node_id in ("129:161", "129:162", "129:163"):
            del prompt[node_id]
        prompt["108"]["inputs"]["filename_prefix"] = "video/Studio-Wan-Extend"
        return prompt, settings, hashlib.sha256(json.dumps(prompt, sort_keys=True).encode()).hexdigest()
    key = operation
    prompt = copy.deepcopy(template) if template is not None else json.loads((WORKFLOWS / TEMPLATES[key]).read_text())
    seed_node, seed_key = seed_input(operation)
    settings = copy.deepcopy(settings)
    settings.setdefault("seed", prompt[seed_node]["inputs"][seed_key])
    prompt[seed_node]["inputs"][seed_key] = settings["seed"]
    if operation in INPUT_NODES:
        prompt[INPUT_NODES[operation]]["inputs"]["image"] = "__STUDIO_INPUT__"
    if operation == "img2video":
        settings = {**VIDEO_DEFAULTS, **settings}
        validate_video(settings)
        prompt["129:93"]["inputs"]["text"] = instruction
        prompt["129:98"]["inputs"].update(width=settings["video_width"], height=settings["video_height"])
        prompt["129:161"]["inputs"]["value"] = settings["video_duration"]
        prompt["129:162"]["inputs"]["value"] = settings["video_fps"]
        interpolate = settings["video_interpolation"]
        prompt["168"]["inputs"].update(fps=settings["video_fps"] * (2 if interpolate else 1),
                                       images=["165" if interpolate else "129:87", 0])
        if not interpolate:
            for node_id in ("165", "166", "167", "129:94"):
                del prompt[node_id]
    elif operation == "upscale":
        prompt["66:57"]["inputs"]["resize_type.multiplier"] = settings["upscale_factor"]
    else:
        prompt["7"]["inputs"]["text"] = instruction
        if operation == "edit":
            prompt["5"]["inputs"]["megapixels"] = settings["edit_resolution"]
        else:
            for node_id in ("15", "16"):
                prompt[node_id]["inputs"].update(zip(("width", "height"), settings["generation_resolution"]))
        reference = prompt.pop("20")["inputs"]["model"]
        next_id = max(20, *(int(node_id) for node_id in prompt)) + 1
        for index, item in enumerate(settings["loras"]):
            node_id = "20" if index == 0 else str(next_id)
            next_id += int(index > 0)
            prompt[node_id] = {"class_type": "LoraLoaderModelOnly", "inputs": {
                "model": reference, "lora_name": item["name"], "strength_model": item["weight"]}}
            reference = [node_id, 0]
        prompt["12"]["inputs"]["model"] = reference
        prompt["19"]["inputs"]["filename_prefix"] = "Studio-Klein9B"
    return prompt, settings, hashlib.sha256(json.dumps(prompt, sort_keys=True).encode()).hexdigest()