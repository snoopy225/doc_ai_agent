"""LLM 보고서 파서 — 파싱 역할 모델(config.llm.models.parsing) 사용.

입력: 보고서 원문 + 인력·프로젝트·WBS 목록 + 규칙 파서의 1차 판별 결과(힌트)
출력: 규칙 파서와 같은 ParsedReport (parser="llm:<provider>/<model>")

LLM 응답은 그대로 믿지 않는다:
- 스키마 검증(pydantic) 실패 → 다음 후보 모델 → 모두 실패하면 규칙 결과로 폴백
- task_id가 WBS에 없으면 matcher로 다시 매칭, 작성자·기간이 이상하면 규칙 결과 값 사용
"""
from __future__ import annotations

import logging
import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.ingest.report_loader import RawReport
from core.llm.client import LLMClient
from core.llm.providers.base import LLMUnavailable
from core.models import HRData, ParsedReport, Period, ReportItem, ReportType, TaskStatus
from core.parse.matcher import TASK_THRESHOLD, Matcher, similarity
from core.parse.rule_parser import split_sections

log = logging.getLogger(__name__)
PROMPT_DIR = Path(__file__).parent / "prompts"

LLM_ITEM_CONF = 0.9            # WBS ID를 정확히 고른 LLM 항목의 신뢰도
LLM_DOC_CONF = 0.9
SWAP_SIMILARITY = 0.5          # LLM이 고른 태스크명과 원문 유사도가 이보다 낮으면 퍼지 매칭 결과와 비교


# ---------------------------------------------------------------------------
# 응답 스키마 — 프로바이더 공통 JSON Schema (Gemini·OpenAI·Claude 모두 수용하는 부분집합)
# ---------------------------------------------------------------------------
def _nullable(t: str, **kw) -> dict:
    return {"type": [t, "null"], **kw}


STATUS_VALUES = [s.value for s in TaskStatus]
RESPONSE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "report_type": {"type": "string", "enum": [t.value for t in ReportType]},
        "author": _nullable("string"),
        "project": _nullable("string"),
        "period_start": _nullable("string", description="YYYY-MM-DD"),
        "period_end": _nullable("string", description="YYYY-MM-DD"),
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task_id": _nullable("string", description="WBS 태스크ID (예: P02-T06) 또는 null"),
                    "task_text": {"type": "string", "description": "보고서 원문의 태스크 표현"},
                    "progress": _nullable("integer", description="0~100"),
                    "status": _nullable("string", enum=[*STATUS_VALUES, None]),
                    "next_plan": _nullable("string"),
                },
                "required": ["task_id", "task_text", "progress", "status", "next_plan"],
                "additionalProperties": False,
            },
        },
        "issues": {"type": "array", "items": {"type": "string"}},
        "requests": {"type": "array", "items": {"type": "string"}},
        "summary": _nullable("string"),
    },
    "required": ["report_type", "author", "project", "period_start", "period_end", "items", "issues",
                 "requests", "summary"],
    "additionalProperties": False,
}


class _LLMItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    task_id: str | None = None
    task_text: str = ""
    progress: float | None = Field(None, ge=0, le=100)
    status: TaskStatus | None = None
    next_plan: str | None = None


class LLMParseOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    report_type: ReportType
    author: str | None = None
    project: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    items: list[_LLMItem] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    requests: list[str] = Field(default_factory=list)
    summary: str | None = None


# ---------------------------------------------------------------------------
@lru_cache(maxsize=None)
def _prompt(name: str) -> str:
    return (PROMPT_DIR / name).read_text(encoding="utf-8")


def build_prompt(raw: RawReport, hr: HRData, hint: ParsedReport) -> str:
    names = {e.emp_id: e.name for e in hr.employees}
    employees = "\n".join(f"{e.emp_id} | {e.name} | {e.job}" for e in hr.employees)
    projects = "\n".join(f"{p.code} | {p.name} | {p.category} | {p.start} ~ {p.end}" for p in hr.projects)
    tasks = "\n".join(f"{t.task_id} | {t.project_code} | {t.name} | {names.get(t.assignee_id, t.assignee_id)} | "
                      f"{t.start} ~ {t.end}" for t in hr.tasks)
    h = (f"유형={hint.report_type.value}, 작성자={hint.author or '미상'}, 프로젝트={hint.project or '-'}, "
         f"기간={hint.period.start} ~ {hint.period.end}")
    return (_prompt("parse_user.md")
            .replace("{{EMPLOYEES}}", employees).replace("{{PROJECTS}}", projects)
            .replace("{{TASKS}}", tasks).replace("{{HINT}}", h)
            .replace("{{FILENAME}}", raw.filename).replace("{{TEXT}}", raw.text.strip()))


def parse_with_llm(raw: RawReport, hr: HRData, client: LLMClient, fallback: ParsedReport,
                   matcher: Matcher | None = None) -> ParsedReport:
    """LLM으로 파싱. 어떤 이유로든 실패하면 fallback(규칙 결과)을 그대로 돌려준다."""
    try:
        resp = client.generate_json(_prompt("parse_system.md"), build_prompt(raw, hr, fallback), RESPONSE_SCHEMA,
                                    validate=LLMParseOut.model_validate)
    except LLMUnavailable as e:
        log.warning("LLM 파싱 실패 → 규칙 결과 사용 (%s): %s", raw.filename, e)
        return fallback
    out = LLMParseOut.model_validate(resp.data)
    return to_parsed_report(out, raw, hr, fallback, matcher or Matcher(hr), parser=f"llm:{resp.model}")


def to_parsed_report(out: LLMParseOut, raw: RawReport, hr: HRData, fallback: ParsedReport, matcher: Matcher,
                     parser: str) -> ParsedReport:
    author = out.author if matcher.employee_by_name(out.author) else fallback.author
    author_emp = matcher.employee_by_name(author)
    period = fallback.period
    if out.period_start and out.period_end and out.period_start <= out.period_end:
        period = Period(start=out.period_start, end=out.period_end)
    project = out.project if out.project in matcher.projects else fallback.project
    rtype = out.report_type
    if rtype != ReportType.PM_WEEKLY:
        project = None

    sections = split_sections(raw.text)
    items: dict[str, ReportItem] = {}           # 같은 태스크가 두 번 나오면 뒤의 것 사용
    loose: list[ReportItem] = []
    for it in out.items:
        if _only_in_plan(it.task_text, sections):
            log.info("계획 섹션에만 있는 항목 제외 (%s): %s", raw.filename, it.task_text)
            continue
        tid, conf = _resolve_task(it, matcher, project, author_emp.emp_id if author_emp else None, period)
        progress = None if it.progress is None else round(it.progress / 100, 4)
        status = it.status
        if status is None and progress is not None:
            status = (TaskStatus.DONE if progress >= 1 else TaskStatus.NOT_STARTED if progress == 0
                      else TaskStatus.IN_PROGRESS)
        item = ReportItem(project=matcher.tasks[tid].project_code if tid else project, task=tid,
                          task_text=it.task_text, progress=progress, status=status, next_plan=it.next_plan,
                          confidence=min(1.0, conf))
        if tid:
            items[tid] = item
        else:
            loose.append(item)

    all_items = [*items.values(), *loose]
    if not all_items and fallback.items:        # LLM이 아무것도 못 찾았는데 규칙 파서는 찾았으면 규칙 쪽 유지
        all_items = fallback.items
    item_conf = (sum(i.confidence for i in all_items) / len(all_items)) if all_items else LLM_DOC_CONF
    doc_conf = round(min(LLM_DOC_CONF, item_conf, 1.0 if author_emp else 0.5), 3)
    issues = [s.strip() for s in out.issues if s and s.strip()]
    return ParsedReport(source_file=raw.filename, report_type=rtype, author=author, project=project,
                        period=period, items=all_items, issues=issues,
                        requests=[s.strip() for s in out.requests if s and s.strip()],
                        summary=out.summary, parser=parser, confidence=doc_conf)


# ---------------------------------------------------------------------------
# LLM 결과 검증 보조
# ---------------------------------------------------------------------------
def _norm(s: str) -> str:
    return re.sub(r"[\s\[\]()·:,\-]+", "", s or "")


def _only_in_plan(task_text: str, sections) -> bool:
    """항목 원문이 '차주 계획' 섹션에만 있고 실적 섹션에는 없으면 True (계획을 실적으로 오인한 경우)."""
    key = _norm(task_text)
    if len(key) < 4 or not sections.plan:
        return False
    in_plan = any(key in _norm(l) or _norm(l) in key for l in sections.plan if len(_norm(l)) >= 4)
    in_done = any(key in _norm(l) or _norm(l) in key for l in sections.done if len(_norm(l)) >= 4)
    return in_plan and not in_done


def _resolve_task(it: _LLMItem, matcher: Matcher, project: str | None, author_id: str | None,
                  period: Period) -> tuple[str | None, float]:
    """LLM이 고른 task_id를 WBS·퍼지 매칭으로 교차 검증."""
    m = matcher.task(it.task_text, project, author_id, (period.start, period.end))
    fuzzy = m.id if m.id and m.score >= TASK_THRESHOLD else None
    tid = it.task_id
    if tid in matcher.tasks:
        if fuzzy and fuzzy != tid and similarity(it.task_text, matcher.tasks[tid].name) < SWAP_SIMILARITY:
            # 고른 태스크 이름과 원문이 거의 안 닮았는데, 이름이 잘 맞는 다른 태스크가 있으면 그쪽을 채택
            return fuzzy, round(min(1.0, m.score) * 0.9, 3)
        return tid, LLM_ITEM_CONF
    if fuzzy:                                   # 없는 ID를 지어냈거나 null → 퍼지 매칭 결과 사용
        return fuzzy, round(min(1.0, m.score) * 0.9, 3)
    return None, 0.3
