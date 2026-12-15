"""OpenAI-compatible /v1/chat/completions and /v1/models wire schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatMessageSchema(BaseModel):
    """Single message in an OpenAI chat completion payload."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str


class ChatCompletionRequest(BaseModel):
    """OpenAI-compatible chat completion request with optional AegisGate controls."""

    model: str = Field(default="aegis-balanced")
    messages: list[ChatMessageSchema] = Field(min_length=1)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=1, le=8192)
    stream: bool = False
    user: str | None = None
    response_format: dict[str, Any] | None = None
    aegis_policy: str | None = None
    aegis_cache_bypass: bool = False


class UsageStats(BaseModel):
    """Token usage accounting compatible with OpenAI clients."""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatCompletionChoice(BaseModel):
    """Single non-streaming completion choice."""

    index: int = 0
    message: ChatMessageSchema
    finish_reason: str = "stop"


class ChatCompletionResponse(BaseModel):
    """OpenAI-compatible chat completion response plus AegisGate telemetry block."""

    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    model: str
    choices: list[ChatCompletionChoice]
    usage: UsageStats
    aegis_meta: dict[str, Any] = Field(default_factory=dict)


class ChatDeltaMessage(BaseModel):
    """Incremental role/content delta inside an SSE chunk."""

    role: str | None = None
    content: str | None = None


class ChatCompletionStreamChoice(BaseModel):
    """Single SSE stream choice."""

    index: int = 0
    delta: ChatDeltaMessage
    finish_reason: str | None = None


class ChatCompletionStreamChunk(BaseModel):
    """OpenAI-compatible SSE chunk frame."""

    id: str
    object: Literal["chat.completion.chunk"] = "chat.completion.chunk"
    created: int
    model: str
    choices: list[ChatCompletionStreamChoice]


class ModelCard(BaseModel):
    """Single model entry in /v1/models."""

    id: str
    object: Literal["model"] = "model"
    created: int
    owned_by: str


class ModelListResponse(BaseModel):
    """OpenAI-compatible /v1/models response."""

    object: Literal["list"] = "list"
    data: list[ModelCard]
