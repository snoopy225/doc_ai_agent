"""역할(parsing / reasoning) → 모델 선택과 호출 정책.

호출 순서 (후보 모델마다):
    캐시 확인 → RPD/RPM 확인(rate_limiter) → API 호출 → 429·5xx면 지수 백오프 재시도
    → 일일 한도 소진·실패 시 fallback_chain의 다음 모델 → 모두 실패하면 LLMUnavailable
호출한 쪽(LLM 파서·페르소나 엔진)은 LLMUnavailable을 받으면 규칙기반 결과로 전환한다.

사용 예:
    client = get_client(cfg, "parsing")          # 쓸 수 없으면 None
    resp = client.generate_json(system, prompt, schema)
    resp.data, resp.model                         # dict, "gemini/gemini-x"
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from core.config import AppConfig, ModelSpec, Role
from core.llm.cache import LLMCache, cache_key
from core.llm.providers import provider_class
from core.llm.providers.base import (LLMError, LLMResponse, LLMUnavailable, Provider, QuotaExceeded,
                                     RetryableError)
from core.llm.rate_limiter import RateLimiter, model_key

log = logging.getLogger(__name__)

USAGE_FILE = "llm_usage.json"
CACHE_DIR = "llm_cache"
BACKOFF_BASE = 2.0                       # 2s, 4s, 8s …
OVERLOAD_RETRIES = 1                     # 5xx(서버 과부하)는 1회만 재시도하고 대체 모델로 — 오래 기다려도 잘 안 풀림
MAX_WAIT = {"fallback_rule": 15.0, "wait": 90.0}   # 429 한 번에 기다릴 수 있는 최대 초


class LLMClient:
    def __init__(self, cfg: AppConfig, role: Role, *, limiter: RateLimiter | None = None,
                 cache: LLMCache | None = None, sleep: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self.role = role
        llm = cfg.llm
        self.candidates: list[ModelSpec] = []
        for s in [llm.models.get(role), *llm.fallback_chain]:     # 같은 모델 중복은 제거 (예: parsing의 대체 = 자기 자신)
            if s is not None and llm.api_key(s.provider) and \
                    model_key(s) not in {model_key(c) for c in self.candidates}:
                self.candidates.append(s)
        self.limiter = limiter or RateLimiter(cfg.paths.processed / USAGE_FILE)
        self.cache = cache or LLMCache(cfg.paths.processed / CACHE_DIR, enabled=llm.cache)
        self._sleep = sleep
        self._providers: dict[str, Provider] = {}
        self._down: set[str] = set()            # 이번 실행에서 과부하(5xx)로 포기한 모델 → 이후 호출은 바로 다음 후보
        self.last_errors: list[str] = []

    @property
    def primary(self) -> ModelSpec | None:
        return self.candidates[0] if self.candidates else None

    def _provider(self, spec: ModelSpec) -> Provider:
        if spec.provider not in self._providers:
            pspec = self.cfg.llm.providers.get(spec.provider)
            base_url = pspec.base_url if pspec else None
            cls = provider_class(spec.provider, base_url)
            self._providers[spec.provider] = cls(self.cfg.llm.api_key(spec.provider), base_url)
        return self._providers[spec.provider]

    # ------------------------------------------------------------------------
    def generate_json(self, system: str, prompt: str, schema: dict, *,
                      validate: Callable[[dict | list], object] | None = None,
                      refresh: bool = False) -> LLMResponse:
        """validate(data)가 예외를 내면 그 모델 결과는 버리고 다음 후보로 넘어간다."""
        return self._run(system, prompt, schema, validate, refresh)

    def generate_text(self, system: str, prompt: str, *, refresh: bool = False) -> LLMResponse:
        return self._run(system, prompt, None, None, refresh)

    def _run(self, system, prompt, schema, validate, refresh) -> LLMResponse:
        self.last_errors = []
        if not self.candidates:
            raise LLMUnavailable(f"{self.role}: 사용 가능한 모델 없음 (API 키 확인)")
        for spec in self.candidates:
            key = cache_key(spec, system, prompt, schema)
            if not refresh and (hit := self.cache.get(key)):
                self.limiter.record(spec, cache_hit=True)
                return LLMResponse(text=hit["text"], model=hit["model"], data=hit.get("data"), cached=True,
                                   input_tokens=hit.get("input_tokens", 0),
                                   output_tokens=hit.get("output_tokens", 0))
            if model_key(spec) in self._down:
                self.last_errors.append(f"{model_key(spec)}: 이번 실행에서 과부하로 건너뜀")
                continue
            try:
                resp = self._call_with_retry(spec, system, prompt, schema)
            except LLMError as e:              # 일일 한도 소진 · 재시도 소진 · 잘못된 요청 → 다음 후보
                self._fail(spec, str(e))
                continue
            except Exception as e:             # 어댑터 생성 실패(SDK 미설치 등)
                self._fail(spec, f"{type(e).__name__}: {e}")
                continue
            if validate is not None:
                try:
                    validate(resp.data)
                except Exception as e:         # pydantic 검증 오류 등 → 캐시하지 않고 다음 후보
                    self._fail(spec, f"응답 검증 실패 {type(e).__name__}: {e}")
                    continue
            self.cache.put(key, {"model": resp.model, "text": resp.text, "data": resp.data,
                                 "input_tokens": resp.input_tokens, "output_tokens": resp.output_tokens})
            return resp
        raise LLMUnavailable(f"{self.role}: 모든 후보 실패 — " + " | ".join(self.last_errors))

    def _fail(self, spec: ModelSpec, reason: str) -> None:
        msg = f"{model_key(spec)}: {reason}"[:500]
        self.last_errors.append(msg)
        log.warning("LLM 실패 → 다음 후보/규칙기반: %s", msg)

    def _call_with_retry(self, spec: ModelSpec, system, prompt, schema) -> LLMResponse:
        provider = self._provider(spec)
        cap = MAX_WAIT[self.cfg.llm.on_quota_exceeded]
        attempt = 0
        while True:
            self.limiter.acquire(spec)                     # RPD 소진이면 QuotaExceeded
            try:
                resp = (provider.generate_json(spec, system, prompt, schema) if schema
                        else provider.generate_text(spec, system, prompt))
            except QuotaExceeded:
                self.limiter.record(spec, error=True)
                self.limiter.mark_exhausted(spec)          # 서버가 일일 한도 소진이라고 하면 로컬 집계도 맞춤
                self._down.add(model_key(spec))
                raise
            except RetryableError as e:
                # Gemini 무료 등급은 503/504 실패도 일일 한도에 잡히는 것이 확인되어 모든 시도를 보수적으로 차감
                self.limiter.record(spec, error=True)
                attempt += 1
                wait = e.retry_after if e.retry_after is not None else BACKOFF_BASE ** attempt
                overloaded = e.status is not None and e.status >= 500
                limit = min(self.cfg.llm.max_retries, OVERLOAD_RETRIES) if overloaded else self.cfg.llm.max_retries
                if attempt > limit:
                    if overloaded:
                        self._down.add(model_key(spec))
                    raise LLMError(f"재시도 {limit}회 초과: {e}") from e
                if wait > cap:
                    raise LLMError(f"대기 {wait:.0f}s 필요 > 허용 {cap:.0f}s "
                                   f"(on_quota_exceeded={self.cfg.llm.on_quota_exceeded}): {e}") from e
                log.info("%s 재시도 %d/%d — %.1fs 대기: %s", model_key(spec), attempt,
                         self.cfg.llm.max_retries, wait, e)
                self._sleep(wait)
                continue
            except LLMError:
                self.limiter.record(spec, error=True)
                raise
            self.limiter.record(spec, resp.input_tokens, resp.output_tokens)
            return resp


def get_client(cfg: AppConfig, role: Role) -> LLMClient | None:
    """역할에 LLM을 쓸 수 있으면 클라이언트, 아니면 None (규칙기반으로 진행)."""
    if not cfg.llm.role_available(role):
        return None
    client = LLMClient(cfg, role)
    return client if client.candidates else None


def usage_report(cfg: AppConfig) -> list[dict]:
    return RateLimiter(cfg.paths.processed / USAGE_FILE).usage_report(cfg.llm.models)
