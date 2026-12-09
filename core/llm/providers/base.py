"""프로바이더 공통 인터페이스와 오류 타입.

어댑터(gemini / openai / anthropic)는 `_call()` 하나만 구현한다.
JSON 강제 방식(응답 스키마)은 어댑터마다 다르지만, 호출하는 쪽은
`generate_text()` / `generate_json()`만 알면 된다.
"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from core.config import ModelSpec


# ---------------------------------------------------------------------------
# 오류 — client.py가 이 분류로 재시도 / 대체 모델 / 규칙기반 전환을 결정
# ---------------------------------------------------------------------------
class LLMError(Exception):
    """재시도해도 소용없는 오류 (잘못된 요청, 인증 실패, 스키마 불일치 등)."""


class RetryableError(LLMError):
    """잠시 후 재시도하면 될 수 있는 오류 (429 분당 한도, 5xx, 네트워크)."""

    def __init__(self, msg: str, retry_after: float | None = None, status: int | None = None):
        super().__init__(msg)
        self.retry_after = retry_after
        self.status = status                # HTTP 상태 (429 분당 한도 / 5xx 서버 과부하 / None 네트워크)


class QuotaExceeded(LLMError):
    """일일 한도(RPD) 소진 — 오늘은 이 모델을 더 쓸 수 없음."""


class LLMUnavailable(LLMError):
    """모든 후보 모델이 실패 → 호출한 쪽에서 규칙기반으로 전환."""


@dataclass
class LLMResponse:
    text: str
    model: str                              # "provider/name"
    input_tokens: int = 0
    output_tokens: int = 0
    data: dict | list | None = field(default=None)   # generate_json 결과
    cached: bool = False


# ---------------------------------------------------------------------------
class Provider(ABC):
    name: str = "base"

    def __init__(self, api_key: str, base_url: str | None = None):
        self.api_key = api_key
        self.base_url = base_url

    @abstractmethod
    def _call(self, spec: ModelSpec, system: str, prompt: str, schema: dict | None) -> LLMResponse:
        """한 번의 API 호출. 실패는 위의 오류 타입으로 변환해서 올린다."""

    def generate_text(self, spec: ModelSpec, system: str, prompt: str) -> LLMResponse:
        return self._call(spec, system, prompt, None)

    def generate_json(self, spec: ModelSpec, system: str, prompt: str, schema: dict) -> LLMResponse:
        resp = self._call(spec, system, prompt, schema)
        resp.data = parse_json(resp.text)
        return resp


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


def parse_json(text: str) -> dict | list:
    """구조화 출력은 보통 순수 JSON이지만, 혹시 코드펜스로 감싸 오면 벗겨서 파싱."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            return json.loads(_FENCE_RE.sub("", text.strip()))
        except json.JSONDecodeError as e:
            raise LLMError(f"JSON 파싱 실패: {e}; 응답 앞부분={text[:200]!r}") from e


_RETRY_RE = re.compile(r"retry(?:Delay| in| after)?[\"':\s]*([\d.]+)\s*s", re.I)


def retry_after_from(text: str) -> float | None:
    """오류 메시지 속 'retryDelay': '34s' / 'retry in 12.5s' 같은 힌트 추출."""
    m = _RETRY_RE.search(text or "")
    return float(m.group(1)) if m else None
