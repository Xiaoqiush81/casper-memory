from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .services.channels import DELIVERY


class ProjectCreate(BaseModel):
    history_only: bool = False
    name: str = Field(min_length=1, max_length=80)
    instructions: str = Field(default="", max_length=10_000)


class ProjectUpdate(BaseModel):
    history_only: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=80)
    instructions: str | None = Field(default=None, max_length=10_000)


class ConversationCreate(BaseModel):
    title: str = Field(default="新对话", max_length=120)
    project_id: str | None = None


class ConversationUpdate(BaseModel):
    cross_recall: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=120)
    project_id: str | None = None


class MessageEdit(BaseModel):
    message: str = Field(min_length=1, max_length=100_000)


class ChatRequest(MessageEdit):
    conversation_id: str
    channel: Literal["home", "piglink"] = "home"
    attachment_ids: list[str] = Field(default_factory=list, max_length=DELIVERY["home"].max_files)


class MemoryCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=20_000)
    kind: str = Field(default="fact", max_length=40)
    status: str = Field(
        default="candidate", pattern="^(candidate|active|archived|rejected)$"
    )
    importance: int = Field(default=3, ge=1, le=5)
    confidence: float = Field(default=0.7, ge=0, le=1)
    triggers: str = Field(default="", max_length=500)


class MemoryUpdate(BaseModel):
    replace_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=160)
    content: str | None = Field(default=None, min_length=1, max_length=20_000)
    kind: str | None = Field(default=None, max_length=40)
    status: str | None = Field(
        default=None, pattern="^(candidate|active|archived|rejected)$"
    )
    importance: int | None = Field(default=None, ge=1, le=5)
    confidence: float | None = Field(default=None, ge=0, le=1)
    triggers: str | None = Field(default=None, max_length=500)
    reason: str = Field(default="manual update", max_length=500)


class BillingUpdate(BaseModel):
    monthly: bool = False
    stop_at_budget: bool = False
    budget_usd: float | None = Field(default=None, gt=0, le=1_000_000)


class SubjectStateUpdate(BaseModel):
    value: str = Field(min_length=1, max_length=20_000)
    reason: str = Field(min_length=1, max_length=500)


class PersonalityEntry(BaseModel):
    key: str = Field(min_length=1, max_length=160, pattern=r"^[a-zA-Z0-9_.-]+$")
    category: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=20_000)


class PersonalityDocument(BaseModel):
    version: int = Field(default=1, ge=1)
    entries: list[PersonalityEntry] = Field(min_length=1, max_length=200)


class ProviderProfileCreate(BaseModel):
    native_audio: bool = False
    name: str = Field(min_length=1, max_length=80)
    provider: str = Field(pattern="^(openai-responses|openai-compatible)$")
    model: str = Field(min_length=1, max_length=160)
    api_base: str = Field(min_length=8, max_length=500)
    api_key: str = Field(min_length=1, max_length=1000)
    reasoning_effort: str = Field(
        default="", pattern="^(|none|minimal|low|medium|high|xhigh|max)$"
    )
    activate: bool = True
    input_price: float | None = Field(default=None, ge=0)
    cached_input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    currency: Literal["USD", "CNY"] = "USD"


class ProviderProfileUpdate(BaseModel):
    native_audio: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=80)
    provider: str | None = Field(
        default=None, pattern="^(openai-responses|openai-compatible)$"
    )
    model: str | None = Field(default=None, min_length=1, max_length=160)
    api_base: str | None = Field(default=None, min_length=8, max_length=500)
    api_key: str | None = Field(default=None, min_length=1, max_length=1000)
    reasoning_effort: str | None = Field(
        default=None, pattern="^(|none|minimal|low|medium|high|xhigh|max)$"
    )
    input_price: float | None = Field(default=None, ge=0)
    cached_input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    currency: Literal["USD", "CNY"] | None = None


class ProviderModelsRequest(BaseModel):
    profile_id: str | None = None
    provider: str | None = Field(
        default=None, pattern="^(openai-responses|openai-compatible)$"
    )
    api_base: str | None = Field(default=None, min_length=8, max_length=500)
    api_key: str | None = Field(default=None, min_length=1, max_length=1000)


class ChatEngineUpdate(BaseModel):
    engine: Literal["api", "codex"]


CodexEffort = Literal["", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"]


class CodexSettingsUpdate(BaseModel):
    model: str = Field(default="", max_length=160)
    reasoning_effort: CodexEffort = ""


class ThemeTokens(BaseModel):
    background: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    panel: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    panel_soft: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    text: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    muted: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    accent: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    accent_strong: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    secondary: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    user_bubble: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    radius: int = Field(default=18, ge=8, le=32)
    font_family: Literal["sans", "serif", "rounded", "mono"] = "sans"
    font_size: int = Field(default=15, ge=13, le=19)
    chat_width: Literal["compact", "standard", "wide"] = "standard"
    density: Literal["compact", "comfortable", "spacious"] = "comfortable"
    bubble_style: Literal["classic", "soft", "outline", "flat"] = "classic"
    surface_style: Literal["glass", "solid", "ambient", "aero", "lagoon"] = "ambient"


class ThemeDocument(BaseModel):
    version: int = Field(default=1, ge=1)
    name: str = Field(min_length=1, max_length=80)
    tokens: ThemeTokens
    custom_css: str = ""
    css_enabled: bool = True
