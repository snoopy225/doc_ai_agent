"""모델별 호출 제한(RPM·RPD)과 일일 사용량 기록.

- RPM: 최근 60초 호출 시각을 메모리에 보관 → 한도 도달 시 다음 슬롯까지 대기
- RPD: 일일 호출 수를 data/processed/llm_usage.json에 프로바이더·모델별로 누적
       (일일 초기화 기준: Gemini는 태평양 시간 자정, 그 외는 로컬 날짜)
- 캐시 적중은 API를 부르지 않으므로 한도에 포함하지 않고 'cache_hits'로만 기록
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from core.config import ModelSpec
from core.llm.providers.base import QuotaExceeded

PACIFIC = ZoneInfo("America/Los_Angeles")
WINDOW_SEC = 60.0
KEEP_DAYS = 14                      # 사용량 파일에 남겨 둘 일수


def model_key(spec: ModelSpec) -> str:
    return f"{spec.provider}/{spec.name}"


def quota_day(provider: str, now: datetime | None = None) -> date:
    """한도가 초기화되는 기준 날짜."""
    if provider.lower().startswith(("gemini", "google")):
        return (now or datetime.now(PACIFIC)).astimezone(PACIFIC).date()
    return (now or datetime.now()).date()


class RateLimiter:
    def __init__(self, usage_path: Path, sleep=time.sleep, clock=time.monotonic):
        self.path = usage_path
        self._sleep = sleep
        self._clock = clock
        self._recent: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    # --- 파일 입출력 -------------------------------------------------------------
    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _write(self, data: dict) -> None:
        days = sorted(data)
        for old in days[:-KEEP_DAYS]:
            data.pop(old, None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def _entry(self, data: dict, spec: ModelSpec) -> dict:
        day = quota_day(spec.provider).isoformat()
        return data.setdefault(day, {}).setdefault(model_key(spec), {
            "requests": 0, "errors": 0, "cache_hits": 0, "input_tokens": 0, "output_tokens": 0})

    # --- 공개 API ---------------------------------------------------------------
    def used_today(self, spec: ModelSpec) -> int:
        day = quota_day(spec.provider).isoformat()
        return self._read().get(day, {}).get(model_key(spec), {}).get("requests", 0)

    def remaining_today(self, spec: ModelSpec) -> int | None:
        return None if spec.rpd is None else max(0, spec.rpd - self.used_today(spec))

    def acquire(self, spec: ModelSpec, max_wait: float = WINDOW_SEC + 1.0) -> None:
        """호출 직전에 부른다. RPD 소진 → QuotaExceeded, RPM 도달 → 대기 후 슬롯 확보."""
        if spec.rpd is not None and self.used_today(spec) >= spec.rpd:
            raise QuotaExceeded(f"{model_key(spec)} 일일 한도 {spec.rpd}회 소진 (로컬 집계)")
        if spec.rpm is None:
            return
        key = model_key(spec)
        with self._lock:
            q = self._recent.setdefault(key, deque())
            while True:
                now = self._clock()
                while q and now - q[0] >= WINDOW_SEC:
                    q.popleft()
                if len(q) < spec.rpm:
                    q.append(now)
                    return
                wait = WINDOW_SEC - (now - q[0]) + 0.05
                if wait > max_wait:
                    raise QuotaExceeded(f"{key} 분당 한도 대기 {wait:.0f}s > 허용 {max_wait:.0f}s")
                self._sleep(wait)

    def record(self, spec: ModelSpec, input_tokens: int = 0, output_tokens: int = 0, *,
               error: bool = False, cache_hit: bool = False, counted: bool = True) -> None:
        """counted=False: 요청이 서버에 도달하지 않은 실패 등 한도에서 빼고 싶을 때."""
        with self._lock:
            data = self._read()
            e = self._entry(data, spec)
            if cache_hit:
                e["cache_hits"] += 1
            else:
                e["requests"] += int(counted)
                e["errors"] += int(error)
                e["input_tokens"] += input_tokens
                e["output_tokens"] += output_tokens
            self._write(data)

    def mark_exhausted(self, spec: ModelSpec) -> None:
        """서버가 일일 한도 소진을 알려 오면 로컬 집계를 한도까지 올려, 오늘은 호출 없이 바로 건너뛰게 한다."""
        if spec.rpd is None:
            return
        with self._lock:
            data = self._read()
            e = self._entry(data, spec)
            e["requests"] = max(e["requests"], spec.rpd)
            self._write(data)

    def usage_report(self, specs: dict[str, ModelSpec]) -> list[dict]:
        """대시보드 사이드바용: 역할별 오늘 사용량 / 한도."""
        data = self._read()
        rows = []
        for role, spec in specs.items():
            day = quota_day(spec.provider).isoformat()
            e = data.get(day, {}).get(model_key(spec), {})
            rows.append({"role": role, "model": model_key(spec), "day": day, "rpd": spec.rpd,
                         "requests": e.get("requests", 0), "cache_hits": e.get("cache_hits", 0),
                         "errors": e.get("errors", 0), "input_tokens": e.get("input_tokens", 0),
                         "output_tokens": e.get("output_tokens", 0)})
        return rows
