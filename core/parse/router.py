"""파서 선택: rule_only / llm_only / hybrid (config.llm.mode).

hybrid: 규칙 파서를 먼저 돌리고, 문서 신뢰도가 임계값 미만인 문서만 LLM으로 재처리.
파싱 역할 LLM을 쓸 수 없으면(꺼짐·키 없음) 항상 규칙 결과를 사용한다.
LLM 호출이 실패하면(한도 소진·오류·스키마 불일치) 그 문서는 규칙 결과로 폴백한다.
"""
from __future__ import annotations

import logging

from core.config import AppConfig
from core.ingest.report_loader import RawReport
from core.llm.client import LLMClient, get_client
from core.models import HRData, ParsedReport
from core.parse.llm_parser import parse_with_llm
from core.parse.matcher import Matcher
from core.parse.rule_parser import parse_report

log = logging.getLogger(__name__)


def needs_llm(rule_result: ParsedReport, cfg: AppConfig) -> bool:
    if not cfg.llm.role_available("parsing"):
        return False
    if cfg.llm.mode == "llm_only":
        return True
    return cfg.llm.mode == "hybrid" and rule_result.confidence < cfg.llm.hybrid_confidence_threshold


def parse_reports(raws: list[RawReport], hr: HRData, cfg: AppConfig,
                  client: LLMClient | None = None) -> list[ParsedReport]:
    matcher = Matcher(hr)
    client = client or get_client(cfg, "parsing")
    results = []
    for raw in raws:
        rule_result = parse_report(raw, matcher)
        if client is not None and needs_llm(rule_result, cfg):
            log.info("LLM 파싱: %s (규칙 신뢰도 %.2f)", raw.filename, rule_result.confidence)
            rule_result = parse_with_llm(raw, hr, client, fallback=rule_result, matcher=matcher)
        results.append(rule_result)
    return results
