"""파서 선택: rule_only / llm_only / hybrid (config.llm.mode).

hybrid: 규칙 파서를 먼저 돌리고, 문서 신뢰도가 임계값 미만인 문서만 LLM으로 재처리.
파싱 역할 LLM을 쓸 수 없으면(꺼짐·키 없음) 항상 규칙 결과를 사용한다.
"""
from __future__ import annotations

import logging

from core.config import AppConfig
from core.ingest.report_loader import RawReport
from core.models import HRData, ParsedReport
from core.parse.matcher import Matcher
from core.parse.rule_parser import parse_report

log = logging.getLogger(__name__)


def needs_llm(rule_result: ParsedReport, cfg: AppConfig) -> bool:
    if not cfg.llm.role_available("parsing"):
        return False
    if cfg.llm.mode == "llm_only":
        return True
    return cfg.llm.mode == "hybrid" and rule_result.confidence < cfg.llm.hybrid_confidence_threshold


def parse_reports(raws: list[RawReport], hr: HRData, cfg: AppConfig) -> list[ParsedReport]:
    matcher = Matcher(hr)
    results = []
    for raw in raws:
        rule_result = parse_report(raw, matcher)
        if needs_llm(rule_result, cfg):
            rule_result = _parse_with_llm(raw, hr, cfg, fallback=rule_result)
        results.append(rule_result)
    return results


def _parse_with_llm(raw: RawReport, hr: HRData, cfg: AppConfig, fallback: ParsedReport) -> ParsedReport:
    # Day 5: core.parse.llm_parser 연결 예정. 그 전까지는 규칙 결과를 그대로 사용.
    log.debug("LLM 파서 미구현 — 규칙 결과 사용: %s", raw.filename)
    return fallback
