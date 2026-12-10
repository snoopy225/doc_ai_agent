"""Anthropic(Claude) 어댑터.

JSON 강제: Structured Outputs — output_config={"format": {"type": "json_schema", "schema": ...}}.
(현재 Claude 모델은 강제 tool_choice를 받지 않으므로 tool-use 방식 대신 이 방식을 쓴다.)
temperature 등 샘플링 파라미터는 현재 API에서 지원하지 않아 보내지 않는다.
"""
from __future__ import annotations

import anthropic
from anthropic import Anthropic

from core.config import ModelSpec
from core.llm.providers.base import LLMError, LLMResponse, Provider, QuotaExceeded, RetryableError

TIMEOUT_SEC = 180


def to_claude_schema(node):
    """공통 스키마 → Claude Structured Outputs가 받는 형태로 변환.

    Claude는 `"type": ["string", "null"]` 같은 타입 배열에 enum을 함께 쓰면 400을 낸다
    ("Enum value ... does not match declared type"). 타입 배열은 anyOf로 풀고, enum의 None은 null 분기로 옮긴다.
    """
    if isinstance(node, list):
        return [to_claude_schema(x) for x in node]
    if not isinstance(node, dict):
        return node
    node = {k: to_claude_schema(v) for k, v in node.items()}
    types = node.get("type")
    if isinstance(types, list) and "null" in types:
        others = [t for t in types if t != "null"]
        body = {k: v for k, v in node.items() if k not in ("type", "description")}
        if "enum" in body:
            body["enum"] = [v for v in body["enum"] if v is not None]
        branch = {"type": others[0] if len(others) == 1 else others, **body}
        out = {"anyOf": [branch, {"type": "null"}]}
        if "description" in node:
            out["description"] = node["description"]
        return out
    return node


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, api_key: str, base_url: str | None = None):
        super().__init__(api_key, base_url)
        self.client = Anthropic(api_key=api_key, base_url=base_url, timeout=TIMEOUT_SEC, max_retries=0)

    def _call(self, spec: ModelSpec, system: str, prompt: str, schema: dict | None) -> LLMResponse:
        kwargs: dict = {
            "model": spec.name,
            "max_tokens": spec.max_output_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            kwargs["system"] = system
        if schema:
            kwargs["output_config"] = {"format": {"type": "json_schema", "schema": to_claude_schema(schema)}}

        try:
            resp = self.client.messages.create(**kwargs)
        except anthropic.RateLimitError as e:
            ra = e.response.headers.get("retry-after") if e.response is not None else None
            raise RetryableError(f"Claude 429: {e.message}", float(ra) if ra else None, status=429) from e
        except (anthropic.APITimeoutError, anthropic.APIConnectionError, anthropic.InternalServerError) as e:
            raise RetryableError(f"Claude 일시 오류: {e}") from e
        except anthropic.APIStatusError as e:
            if e.status_code in (402,) or "spend limit" in str(e).lower() or "credit" in str(e).lower():
                raise QuotaExceeded(f"Claude 사용 한도/잔액 문제: {e.message}") from e
            if e.status_code in (529,) or e.status_code >= 500:
                raise RetryableError(f"Claude {e.status_code}: {e.message}") from e
            raise LLMError(f"Claude {e.status_code}: {e.message}") from e

        if resp.stop_reason == "refusal":
            raise LLMError("Claude가 요청을 거절함 (stop_reason=refusal)")
        if resp.stop_reason == "max_tokens":
            raise LLMError(f"Claude 응답이 max_tokens({spec.max_output_tokens})에서 잘림")
        text = "".join(b.text for b in resp.content if b.type == "text")
        if not text:
            raise LLMError(f"Claude 빈 응답 (stop_reason={resp.stop_reason})")
        return LLMResponse(text=text, model=f"{self.name}/{spec.name}",
                           input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens)
