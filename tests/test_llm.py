"""LLM 계층 단위 테스트 — 가짜 프로바이더로 네트워크 없이 검증."""
from datetime import date, datetime
from pathlib import Path

import pytest

from core.config import ModelSpec, ProviderSpec, load_config
from core.ingest.report_loader import RawReport
from core.llm.cache import LLMCache
from core.llm.client import LLMClient
from core.llm.providers.base import (LLMError, LLMResponse, LLMUnavailable, Provider, QuotaExceeded,
                                     RetryableError, parse_json, retry_after_from)
from core.llm.rate_limiter import RateLimiter
from core.models import ParsedReport, Period, ReportType

ROOT = Path(__file__).resolve().parents[1]
HAS_EXCEL = any((ROOT / "data/raw/hr").glob("*.xlsx"))


# --- 가짜 프로바이더 -------------------------------------------------------------
class FakeProvider(Provider):
    """script: 호출마다 순서대로 꺼내 쓸 결과 (예외 인스턴스면 raise, 문자열이면 응답 텍스트)."""
    script: dict[str, list] = {}
    calls: list[str] = []

    def _call(self, spec, system, prompt, schema):
        FakeProvider.calls.append(spec.name)
        nxt = FakeProvider.script[spec.name].pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return LLMResponse(text=nxt, model=f"{spec.provider}/{spec.name}", input_tokens=10, output_tokens=5)


def spec(name, rpm=None, rpd=None):
    return ModelSpec(provider="fake", name=name, rpm=rpm, rpd=rpd)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    c = load_config()
    c.paths.processed = tmp_path
    c.llm.enabled, c.llm.mode = True, "hybrid"
    c.llm.providers = {"fake": ProviderSpec(api_key_env="FAKE_KEY")}
    c.llm.models = {"parsing": spec("primary"), "reasoning": spec("primary")}
    c.llm.fallback_chain = [spec("backup"), spec("primary")]          # 중복은 자동 제거
    c.llm.max_retries = 3
    monkeypatch.setenv("FAKE_KEY", "x")
    monkeypatch.setattr("core.llm.client.provider_class", lambda p, b=None: FakeProvider)
    FakeProvider.calls = []
    return c


def client(cfg):
    return LLMClient(cfg, "parsing", sleep=lambda s: None)


SCHEMA = {"type": "object"}


# --- 기본 유틸 -------------------------------------------------------------------
def test_parse_json_strips_fence():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(LLMError):
        parse_json("not json")


def test_retry_after_hint():
    assert retry_after_from("... 'retryDelay': '34s' ...") == 34.0
    assert retry_after_from("nothing") is None


# --- 호출 제한 -------------------------------------------------------------------
def test_rate_limiter_rpd_and_counting(tmp_path):
    lim = RateLimiter(tmp_path / "u.json")
    s = spec("m", rpd=2)
    lim.record(s, 5, 5)
    lim.record(s, error=True, counted=False)        # 503 등은 한도에 미차감
    assert lim.used_today(s) == 1 and lim.remaining_today(s) == 1
    lim.record(s, cache_hit=True)
    lim.acquire(s)
    lim.record(s, 1, 1)
    with pytest.raises(QuotaExceeded):
        lim.acquire(s)


def test_rate_limiter_rpm_waits(tmp_path):
    t = [0.0]
    slept = []
    lim = RateLimiter(tmp_path / "u.json", sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)),
                      clock=lambda: t[0])
    s = spec("m", rpm=2)
    lim.acquire(s), lim.acquire(s)
    lim.acquire(s)                                    # 3번째는 60초 창이 빌 때까지 대기
    assert slept and 59 < slept[0] <= 60.1


# --- 클라이언트 정책 -------------------------------------------------------------
def test_candidates_dedup(cfg):
    assert [s.name for s in client(cfg).candidates] == ["primary", "backup"]


def test_retry_then_success_and_cache(cfg):
    FakeProvider.script = {"primary": [RetryableError("429", status=429), '{"ok": 1}']}
    c = client(cfg)
    r = c.generate_json("sys", "p", SCHEMA)
    assert r.data == {"ok": 1} and not r.cached
    r2 = c.generate_json("sys", "p", SCHEMA)                       # 같은 입력 → 캐시, 호출 없음
    assert r2.cached and FakeProvider.calls == ["primary", "primary"]
    usage = RateLimiter(cfg.paths.processed / "llm_usage.json").usage_report({"parsing": spec("primary")})[0]
    assert usage["requests"] == 2 and usage["cache_hits"] == 1     # 429도 한도에 차감


def test_overload_falls_back_and_breaks_circuit(cfg):
    busy = lambda: RetryableError("503 high demand", status=503)  # noqa: E731
    FakeProvider.script = {"primary": [busy(), busy()], "backup": ['{"v": 1}', '{"v": 2}']}
    c = client(cfg)
    assert c.generate_json("s", "a", SCHEMA).model == "fake/backup"
    assert c.generate_json("s", "b", SCHEMA).data == {"v": 2}      # primary는 이번 실행에서 건너뜀
    assert FakeProvider.calls == ["primary", "primary", "backup", "backup"]


def test_validation_failure_tries_next_and_quota(cfg):
    FakeProvider.script = {"primary": ['{"bad": 1}'], "backup": [QuotaExceeded("day")]}

    def validate(d):
        assert "good" in d

    with pytest.raises(LLMUnavailable):
        client(cfg).generate_json("s", "p", SCHEMA, validate=validate)
    assert not any(LLMCache(cfg.paths.processed / "llm_cache").folder.glob("*.json"))   # 실패 결과는 캐시 안 함


def test_non_retryable_error_skips_to_backup(cfg):
    FakeProvider.script = {"primary": [LLMError("400 bad request")], "backup": ['{"x": 1}']}
    assert client(cfg).generate_json("s", "p", SCHEMA).data == {"x": 1}


# --- LLM 파서 후처리 (실제 WBS 필요) --------------------------------------------
@pytest.mark.skipif(not HAS_EXCEL, reason="generate_mock_data.py 먼저 실행")
def test_llm_parser_guards():
    from core.ingest.excel_loader import load_hr
    from core.parse.llm_parser import LLMParseOut, to_parsed_report
    from core.parse.matcher import Matcher

    hr = load_hr(ROOT / "data/raw/hr", date(2026, 12, 4))
    text = ("제목: [주간보고] 2026.11.23 ~ 11.27 / 최지우\n\n1. 금주 실적\n"
            " - [P02] 사내 시범 운영 및 피드백 반영 : 진척 30%\n\n2. 차주 계획\n"
            " - [P06] 요구사항 분석 및 SDK 범위 정의 착수 예정\n")
    raw = RawReport(path=Path("주간보고_최지우_20261127.txt"), text=text, sha256="x", modified=datetime.now())
    fallback = ParsedReport(source_file=raw.filename, report_type=ReportType.PERSONAL_WEEKLY, author="최지우",
                            period=Period(start=date(2026, 11, 23), end=date(2026, 11, 27)))
    out = LLMParseOut.model_validate({
        "report_type": "personal_weekly", "author": "없는사람", "project": None,
        "period_start": "2026-11-23", "period_end": "2026-11-27", "issues": [], "requests": [], "summary": None,
        "items": [
            # LLM이 엉뚱한 ID(P02-T04)를 고름 → 이름이 정확히 맞는 P02-T07로 교정
            {"task_id": "P02-T04", "task_text": "[P02] 사내 시범 운영 및 피드백 반영", "progress": 30,
             "status": None, "next_plan": None},
            # 차주 계획에만 있는 항목 → 제외
            {"task_id": "P06-T01", "task_text": "[P06] 요구사항 분석 및 SDK 범위 정의 착수 예정", "progress": 5,
             "status": "진행", "next_plan": None},
        ]})
    r = to_parsed_report(out, raw, hr, fallback, Matcher(hr), parser="llm:fake/m")
    assert [(i.task, i.progress, i.status.value) for i in r.items] == [("P02-T07", 0.3, "진행")]
    assert r.author == "최지우"                     # 인력 목록에 없는 작성자 → 규칙 결과 사용
    assert r.parser == "llm:fake/m"


@pytest.mark.skipif(not HAS_EXCEL, reason="generate_mock_data.py 먼저 실행")
def test_router_falls_back_when_llm_unavailable(cfg):
    from core.ingest.excel_loader import load_hr
    from core.ingest.report_loader import load_reports
    from core.parse.router import parse_reports

    hr = load_hr(ROOT / "data/raw/hr", date(2026, 12, 4))
    raws = [r for r in load_reports(ROOT / "data/raw/reports") if "최지우" in r.filename][:2]
    FakeProvider.script = {"primary": [LLMError("x")] * 4, "backup": [LLMError("y")] * 4}
    cfg.llm.mode = "llm_only"
    parsed = parse_reports(raws, hr, cfg, client=client(cfg))
    assert all(p.parser == "rule" for p in parsed)
