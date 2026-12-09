"""Google Gemini 어댑터 (google-genai SDK).

JSON 강제: response_mime_type="application/json" + response_json_schema(표준 JSON Schema).
"""
from __future__ import annotations

from google import genai
from google.genai import errors, types

from core.config import ModelSpec
from core.llm.providers.base import (LLMError, LLMResponse, Provider, QuotaExceeded, RetryableError,
                                     retry_after_from)

TIMEOUT_MS = 120_000


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, api_key: str, base_url: str | None = None):
        super().__init__(api_key, base_url)
        opts = types.HttpOptions(timeout=TIMEOUT_MS, base_url=base_url) if base_url else \
            types.HttpOptions(timeout=TIMEOUT_MS)
        self.client = genai.Client(api_key=api_key, http_options=opts)   # 재시도는 client.py가 담당

    def _call(self, spec: ModelSpec, system: str, prompt: str, schema: dict | None) -> LLMResponse:
        config = types.GenerateContentConfig(
            system_instruction=system or None,
            temperature=spec.temperature,
            max_output_tokens=spec.max_output_tokens,
            **({"response_mime_type": "application/json", "response_json_schema": schema} if schema else {}),
        )
        try:
            resp = self.client.models.generate_content(model=spec.name, contents=prompt, config=config)
        except errors.ClientError as e:
            msg = str(e)
            if e.code == 429:
                if "PerDay" in msg or "per day" in msg.lower():
                    raise QuotaExceeded(f"Gemini 일일 한도 소진: {spec.name}") from e
                raise RetryableError(f"Gemini 429: {e.message}", retry_after_from(msg), status=429) from e
            raise LLMError(f"Gemini {e.code} {e.status}: {e.message}") from e
        except errors.ServerError as e:
            raise RetryableError(f"Gemini {e.code}: {e.message}", retry_after_from(str(e)), status=e.code) from e
        except errors.APIError as e:
            raise LLMError(f"Gemini {e.code}: {e.message}") from e
        except Exception as e:                       # SDK 내부 HTTP 클라이언트(httpx2 등)의 타임아웃·연결 오류
            name = type(e).__name__
            if any(k in name for k in ("Timeout", "Connect", "Network", "Transport", "Protocol")):
                raise RetryableError(f"Gemini 네트워크 오류 {name}: {e}") from e
            raise LLMError(f"Gemini 호출 오류 {name}: {e}") from e

        text = resp.text
        if not text:
            reason = resp.candidates[0].finish_reason if resp.candidates else "응답 없음"
            raise LLMError(f"Gemini 빈 응답 (finish_reason={reason})")
        um = resp.usage_metadata
        return LLMResponse(text=text, model=f"{self.name}/{spec.name}",
                           input_tokens=(um.prompt_token_count or 0) if um else 0,
                           output_tokens=((um.candidates_token_count or 0) + (um.thoughts_token_count or 0))
                           if um else 0)
