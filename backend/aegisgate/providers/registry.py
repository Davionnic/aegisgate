"""Provider registry managing live HTTP adapters, mock-chaos fallbacks, and runtime chaos."""

from __future__ import annotations

from aegisgate.config import Settings
from aegisgate.domain.enums import ProviderName
from aegisgate.providers.anthropic_http import AnthropicHTTPProvider
from aegisgate.providers.base import BaseLLMProvider
from aegisgate.providers.gemini_http import GeminiHTTPProvider
from aegisgate.providers.mock_chaos import ChaosState, MockChaosProvider
from aegisgate.providers.openai_compat_http import OpenAICompatHTTPProvider
from aegisgate.providers.pricing import DEFAULT_MODEL_FOR_PROVIDER

_UNSET = object()


def _coerce_provider(name: ProviderName | str) -> ProviderName:
    if isinstance(name, ProviderName):
        return name
    return ProviderName(name.strip().lower())


class ProviderRegistry:
    """Central registry of LLM provider adapters and mutable chaos-injection states."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._chaos: dict[ProviderName, ChaosState] = {
            provider: ChaosState() for provider in ProviderName
        }
        self._default_models: dict[ProviderName, str] = dict(DEFAULT_MODEL_FOR_PROVIDER)
        self._providers: dict[ProviderName, BaseLLMProvider] = {}
        self._register_providers(settings)

    def _register_providers(self, settings: Settings) -> None:
        # OpenAI
        if settings.openai_api_key:
            self._providers[ProviderName.OPENAI] = OpenAICompatHTTPProvider(
                provider_name=ProviderName.OPENAI,
                base_url="https://api.openai.com/v1",
                default_model=self._default_models[ProviderName.OPENAI],
                api_key=settings.openai_api_key,
            )
        else:
            self._providers[ProviderName.OPENAI] = MockChaosProvider(
                provider_name=ProviderName.OPENAI,
                default_model=self._default_models[ProviderName.OPENAI],
                chaos_state=self._chaos[ProviderName.OPENAI],
            )

        # Groq (OpenAI-compatible)
        if settings.groq_api_key:
            self._providers[ProviderName.GROQ] = OpenAICompatHTTPProvider(
                provider_name=ProviderName.GROQ,
                base_url="https://api.groq.com/openai/v1",
                default_model=self._default_models[ProviderName.GROQ],
                api_key=settings.groq_api_key,
            )
        else:
            self._providers[ProviderName.GROQ] = MockChaosProvider(
                provider_name=ProviderName.GROQ,
                default_model=self._default_models[ProviderName.GROQ],
                chaos_state=self._chaos[ProviderName.GROQ],
            )

        # Anthropic
        if settings.anthropic_api_key:
            self._providers[ProviderName.ANTHROPIC] = AnthropicHTTPProvider(
                api_key=settings.anthropic_api_key,
                default_model=self._default_models[ProviderName.ANTHROPIC],
            )
        else:
            self._providers[ProviderName.ANTHROPIC] = MockChaosProvider(
                provider_name=ProviderName.ANTHROPIC,
                default_model=self._default_models[ProviderName.ANTHROPIC],
                chaos_state=self._chaos[ProviderName.ANTHROPIC],
            )

        # Gemini
        if settings.gemini_api_key:
            self._providers[ProviderName.GEMINI] = GeminiHTTPProvider(
                api_key=settings.gemini_api_key,
                default_model=self._default_models[ProviderName.GEMINI],
            )
        else:
            self._providers[ProviderName.GEMINI] = MockChaosProvider(
                provider_name=ProviderName.GEMINI,
                default_model=self._default_models[ProviderName.GEMINI],
                chaos_state=self._chaos[ProviderName.GEMINI],
            )

        # Ollama (local mock-chaos fallback by default for zero-dependency startup)
        self._providers[ProviderName.OLLAMA] = MockChaosProvider(
            provider_name=ProviderName.OLLAMA,
            default_model=self._default_models[ProviderName.OLLAMA],
            chaos_state=self._chaos[ProviderName.OLLAMA],
        )

        # Built-in Mock provider
        self._providers[ProviderName.MOCK] = MockChaosProvider(
            provider_name=ProviderName.MOCK,
            default_model=self._default_models[ProviderName.MOCK],
            chaos_state=self._chaos[ProviderName.MOCK],
        )

    def get_provider(self, name: ProviderName | str) -> BaseLLMProvider:
        """Return the registered adapter for the given provider."""
        provider_enum = _coerce_provider(name)
        return self._providers[provider_enum]

    def is_live(self, name: ProviderName | str) -> bool:
        """Return True if the provider is backed by a live external HTTP adapter."""
        return self.get_provider(name).is_live

    def default_model_for(self, name: ProviderName | str) -> str:
        """Return the default model identifier for the given provider."""
        provider_enum = _coerce_provider(name)
        return self._default_models[provider_enum]

    def list_provider_names(self) -> list[ProviderName]:
        """Return all registered provider names in canonical enum order."""
        return list(self._providers.keys())

    def get_chaos(self, name: ProviderName | str) -> ChaosState:
        """Return the mutable ChaosState associated with the given provider."""
        provider_enum = _coerce_provider(name)
        return self._chaos[provider_enum]

    def update_chaos(
        self,
        name: ProviderName | str,
        *,
        error_rate: float | None = None,
        added_latency_ms: int | None = None,
        force_status: int | None | object = _UNSET,
    ) -> ChaosState:
        """Update runtime chaos parameters in-place for the given provider."""
        state = self.get_chaos(name)
        if error_rate is not None:
            state.error_rate = max(0.0, min(1.0, float(error_rate)))
        if added_latency_ms is not None:
            state.added_latency_ms = max(0, int(added_latency_ms))
        if force_status is not _UNSET:
            state.force_status = None if force_status is None else int(force_status)  # type: ignore[call-overload]
        return state

    def reset_all_chaos(self) -> None:
        """Reset chaos parameters for every provider back to clean defaults."""
        for state in self._chaos.values():
            state.error_rate = 0.0
            state.added_latency_ms = 0
            state.force_status = None

    async def aclose(self) -> None:
        """Close all underlying HTTP clients cleanly."""
        for provider in self._providers.values():
            await provider.aclose()
