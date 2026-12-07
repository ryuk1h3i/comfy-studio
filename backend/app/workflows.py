import copy
import hashlib
import json
import math
import secrets

from .config import VIDEO_ASSET_FIELDS, VIDEO_DEFAULTS, WORKFLOWS

TEMPLATES = {
    "create": "flux2-klein-9b-q4-create-api.json",
    "edit": "flux2-klein-9b-q4-edit-api.json",
    "upscale": "seedvr2-upscale-api.json",
    "img2video": "wan2.2-14b-i2v-api.json",
}
INPUT_NODES = {"edit": "4", "upscale": "1", "img2video": "97"}
SEED_INPUTS = {"upscale": ("66:54", "seed"), "img2video": ("129:86", "noise_seed")}
OUTPUT_NODES = {"create": "19", "edit": "19", "upscale": "9", "img2video": "108"}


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
    if type(settings["video_turbo"]) is not bool:
        raise ValueError("Video: Turbo non valido")
    for key in VIDEO_ASSET_FIELDS:
        name = settings[key]
        if not isinstance(name, str) or len(name) > 256 or any(ord(char) < 32 for char in name):
            raise ValueError("Video: nome del file non valido")
        settings[key] = name.strip()


def new_seed(previous):
    return (int(previous) + 1 + secrets.randbelow(2**32 - 1)) % 2**32


def build(operation, settings, instruction, template=None):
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
        for key, (node_id, _, field) in VIDEO_ASSET_FIELDS.items():
            if settings[key]:
                prompt[node_id]["inputs"][field] = settings[key]
        prompt["129:131"]["inputs"]["value"] = settings["video_turbo"]
        if not settings["video_turbo"]:
            for switch_id, lora_id in (("129:116", "129:101"), ("129:117", "129:102")):
                inputs = prompt[switch_id]["inputs"]
                inputs["on_true"] = inputs["on_false"]
                del prompt[lora_id]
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