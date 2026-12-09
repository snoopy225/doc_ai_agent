"""OpenAI(GPT) 어댑터 — base_url을 주면 OpenAI 호환 서버(Ollama·vLLM 등)에도 사용.

JSON 강제: Chat Completions의 Structured Outputs(response_format=json_schema).
"""
from __future__ import annotations

import openai
from openai import OpenAI

from core.config import ModelSpec
from core.llm.providers.base import LLMError, LLMResponse, Provider, QuotaExceeded, RetryableError

TIMEOUT_SEC = 120


class OpenAIProvider(Provider):
    name = "openai"

    def __init__(self, api_key: str, base_url: str | None = None):
        super().__init__(api_key, base_url)
        self.client = OpenAI(api_key=api_key, base_url=base_url, timeout=TIMEOUT_SEC, max_retries=0)
        self._no_temperature: set[str] = set()      # temperature를 거부한 모델(추론 계열) 기억

    def _call(self, spec: ModelSpec, system: str, prompt: str, schema: dict | None) -> LLMResponse:
        kwargs: dict = {
            "model": spec.name,
            "messages": ([{"role": "system", "content": system}] if system else [])
                        + [{"role": "user", "content": prompt}],
            "max_completion_tokens": spec.max_output_tokens,
        }
        if schema:
            kwargs["response_format"] = {"type": "json_schema",
                                         "json_schema": {"name": "output", "schema": schema, "strict": False}}
        if spec.name not in self._no_temperature:
            kwargs["temperature"] = spec.temperature

        try:
            try:
                resp = self.client.chat.completions.create(**kwargs)
            except openai.BadRequestError as e:
                if "temperature" not in str(e) or "temperature" not in kwargs:
                    raise
                self._no_temperature.add(spec.name)          # 기본값만 허용하는 모델 → 빼고 재요청
                kwargs.pop("temperature")
                resp = self.client.chat.completions.create(**kwargs)
        except openai.RateLimitError as e:
            if "quota" in str(e).lower():
                raise QuotaExceeded(f"OpenAI 한도/잔액 소진: {spec.name}") from e
            ra = e.response.headers.get("retry-after") if e.response is not None else None
            raise RetryableError(f"OpenAI 429: {e}", float(ra) if ra else None, status=429) from e
        except (openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError) as e:
            raise RetryableError(f"OpenAI 일시 오류: {e}") from e
        except openai.APIStatusError as e:
            raise LLMError(f"OpenAI {e.status_code}: {e}") from e

        choice = resp.choices[0]
        text = choice.message.content
        if not text:
            refusal = getattr(choice.message, "refusal", None)
            raise LLMError(f"OpenAI 빈 응답 (finish_reason={choice.finish_reason}, refusal={refusal})")
        u = resp.usage
        return LLMResponse(text=text, model=f"{self.name}/{spec.name}",
                           input_tokens=u.prompt_tokens if u else 0, output_tokens=u.completion_tokens if u else 0)
