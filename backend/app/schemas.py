from typing import Literal
from pydantic import BaseModel, Field

MediaType = Literal["image", "video"]
ComfyOperation = Literal["create", "edit", "upscale", "img2video"]


class ComfyNodeInput(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    url: str = Field(min_length=1, max_length=2048)
    operations: list[ComfyOperation] = Field(min_length=1, max_length=4)


class OllamaConnectionInput(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
    url: str = Field(min_length=1, max_length=2048)
    model: str = Field(default="", max_length=255)
    clothing_model: str = Field(default="", max_length=255)
    roles: list[Literal["prompt", "clothing"]] | None = Field(default=None, max_length=2)


class ConnectionsInput(BaseModel):
    comfy_nodes: list[ComfyNodeInput] = Field(min_length=1, max_length=32)
    ollama_hosts: list[OllamaConnectionInput] = Field(max_length=32)
    active_ollama: str | None = Field(default=None, max_length=64)


class OllamaModelsInput(BaseModel):
    url: str = Field(min_length=1, max_length=2048)

class LoginInput(BaseModel):
    password: str = Field(max_length=1024)


class PrivacyInput(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    pin: str = Field(default="", pattern=r"^(?:[0-9]{6,12})?$")


class PinInput(BaseModel):
    pin: str = Field(pattern=r"^[0-9]{6,12}$")


class PromptInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=12000)
    category: str = Field(default="", max_length=80)
    tags: list[str] = Field(default_factory=list, max_length=30)
    favorite: bool = False
    media_type: MediaType = "image"
    version: int | None = None


class PromptBulkInput(BaseModel):
    items: list[PromptInput] = Field(min_length=1, max_length=100)


class PromptAssistInput(BaseModel):
    text: str = Field(min_length=1, max_length=12000)
    media_type: MediaType = "image"


class JobInput(BaseModel):
    token: str = Field(min_length=8, max_length=100)
    operation: Literal["create", "edit", "upscale", "img2video"] = "create"
    input_id: str | None = None
    prompt_id: str | None = None
    instruction: str = Field(default="", max_length=16000)
    use_active: bool = False
    action: Literal["normal", "repeat", "vary"] = "normal"
    settings: dict = Field(default_factory=dict)