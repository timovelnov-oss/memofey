"""Общие схемы запросов."""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class AuthStartIn(BaseModel):
    device_name: str = Field(default="Android", max_length=60)


class AuthStartOut(BaseModel):
    code: str
    expires_in: int
    bot_username: str
    deep_link: str


class AuthClaimIn(BaseModel):
    code: str = Field(min_length=4, max_length=12)
    device_name: str = Field(default="Android", max_length=60)


class AuthClaimOut(BaseModel):
    token: str
    user: dict
    limits: dict
    settings: dict


class ChatCreateIn(BaseModel):
    title: Optional[str] = None


class ChatPatchIn(BaseModel):
    title: Optional[str] = Field(default=None, max_length=120)
    pinned: Optional[bool] = None


class SettingsPatch(BaseModel):
    model: Optional[str] = None
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    top_p: Optional[float] = Field(default=None, gt=0, le=1)
    thinking: Optional[bool] = None
    effort: Optional[str] = None
    answer_length: Optional[str] = None
    agent: Optional[bool] = None
    search: Optional[bool] = None
    max_tokens: Optional[int] = Field(default=None, ge=64, le=65536)
    system_prompt: Optional[str] = Field(default=None, max_length=4000)
    theme: Optional[str] = None
    accent: Optional[str] = Field(default=None, max_length=16)
    font_size: Optional[int] = Field(default=None, ge=11, le=24)
    send_on_enter: Optional[bool] = None
    stream: Optional[bool] = None
    agent_max_steps: Optional[int] = Field(default=None, ge=1, le=40)
    agent_auto_zip: Optional[bool] = None
    agent_allow_delete: Optional[bool] = None
    agent_workspace_quota_mb: Optional[int] = Field(default=None, ge=10, le=2048)
    agent_allow_any_ext: Optional[bool] = None
    agent_disabled_tools: Optional[list[str]] = Field(default=None, max_length=40)
    max_upload_mb: Optional[int] = Field(default=None, ge=1, le=100)
    reasoning_view: Optional[bool] = None


class SendIn(BaseModel):
    text: str = Field(default="", max_length=32000)
    file_ids: list[str] = Field(default_factory=list)
    attachment_paths: list[str] = Field(default_factory=list)
    model: Optional[str] = None
    regenerate: bool = False


class RoleIn(BaseModel):
    role: str


class BanIn(BaseModel):
    banned: bool
    reason: str = ""


class TokensIn(BaseModel):
    amount: int
    note: str = ""


class BroadcastIn(BaseModel):
    text: str = Field(min_length=1, max_length=3500)


class BalanceIn(BaseModel):
    provider: str = Field(min_length=2, max_length=40)
    amount: float = 0.0
    note: str = Field(default="", max_length=200)


class MultiplierIn(BaseModel):
    model_key: str = Field(min_length=2, max_length=80)
    # Шаг 0,1: поле принимает 1.2, 0.5, 15.0 — но не 1.23.
    # Нижняя граница 0,1: при нуле токены не расходуют дневной лимит.
    multiplier: float = Field(ge=0.1, le=100.0, multiple_of=0.1)


class AnyDict(BaseModel):
    data: dict[str, Any] = Field(default_factory=dict)