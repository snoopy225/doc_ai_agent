"""프로바이더 어댑터 레지스트리.

config의 provider 이름 → 어댑터 클래스. SDK import는 실제로 쓸 때만 한다
(예: Gemini만 쓰면 openai·anthropic 패키지를 읽지 않음).
"""
from __future__ import annotations

from core.llm.providers.base import Provider


def provider_class(provider: str, base_url: str | None = None) -> type[Provider]:
    key = provider.lower()
    if key.startswith("gemini") or key.startswith("google"):
        from core.llm.providers.gemini import GeminiProvider
        return GeminiProvider
    if key.startswith("anthropic") or key.startswith("claude"):
        from core.llm.providers.anthropic import AnthropicProvider
        return AnthropicProvider
    if key.startswith("openai") or base_url:            # OpenAI 및 OpenAI 호환 서버(Ollama·vLLM 등)
        from core.llm.providers.openai import OpenAIProvider
        return OpenAIProvider
    raise ValueError(f"지원하지 않는 provider: {provider} (gemini | openai | anthropic 또는 base_url 지정)")
