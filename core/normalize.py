"""파싱 결과 정규화: 태스크별 최신 실적 확정 + 개인/PM 보고 충돌 해소 + 보고 제출 현황.

규칙
1. 태스크마다 기준일 이전 보고 중 '가장 최근 날짜'의 값을 채택 (일일보고가 주간보고보다 최신이면 덮어씀)
2. 같은 날짜에 여러 보고가 있으면 config.progress.report_priority로 결정
   - personal: 개인 보고(일일 > 주간) 우선   - pm: PM 보고 우선   - latest: 신뢰도 높은 쪽
   값이 5%p 이상 다르면 conflicts에 기록 → 대시보드에서 확인
3. 보고가 한 번도 없는 태스크는 엑셀 '진척률(기준일)' 값을 사용 (source = excel_baseline)
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from core.models import HRData, ParsedReport, ReportType, TaskStatus

CONFLICT_GAP = 0.05
Priority = Literal["personal", "pm", "latest"]

_TYPE_RANK = {
    "personal": {ReportType.PERSONAL_DAILY: 0, ReportType.PERSONAL_WEEKLY: 1, ReportType.PM_WEEKLY: 2},
    "pm": {ReportType.PM_WEEKLY: 0, ReportType.PERSONAL_DAILY: 1, ReportType.PERSONAL_WEEKLY: 2},
}


@dataclass(frozen=True)
class Observation:
    task_id: str
    progress: float
    status: TaskStatus | None
    as_of: date
    report_type: ReportType
    source_file: str
    author: str | None
    confidence: float


class Conflict(BaseModel):
    source_file: str
    report_type: ReportType
    progress: float


class TaskProgress(BaseModel):
    task_id: str
    project_code: str
    actual: float
    status: TaskStatus | None = None
    source: Literal["report", "excel_baseline"]
    source_file: str | None = None
    report_type: ReportType | None = None
    as_of: date | None = None
    confidence: float = 1.0
    conflicts: list[Conflict] = Field(default_factory=list)
    report_count: int = 0                  # 기준일까지 이 태스크가 언급된 보고 수


class Submission(BaseModel):
    kind: Literal["personal_weekly", "pm_weekly"]
    who: str                               # 작성자 이름 또는 프로젝트 코드
    week_start: date
    week_end: date
    source_file: str | None                # None = 미제출


class UnmatchedItem(BaseModel):
    source_file: str
    task_text: str
    reason: str


class IssueNote(BaseModel):
    source_file: str
    author: str | None
    project: str | None                    # PM 보고서의 대상 프로젝트 (개인 보고는 None)
    as_of: date
    text: str


class NormalizedResult(BaseModel):
    base_date: date
    tasks: dict[str, TaskProgress]
    submissions: list[Submission]
    unmatched: list[UnmatchedItem]
    issues: list["IssueNote"]


def normalize(reports: list[ParsedReport], hr: HRData, base_date: date,
              priority: Priority = "personal") -> NormalizedResult:
    observations: dict[str, list[Observation]] = defaultdict(list)
    unmatched: list[UnmatchedItem] = []
    issues: list[IssueNote] = []
    valid_tasks = {t.task_id for t in hr.tasks}

    for r in reports:
        if r.period.end > base_date:
            continue                                         # 기준일 이후 보고는 제외
        for it in r.items:
            if it.task not in valid_tasks:
                unmatched.append(UnmatchedItem(source_file=r.source_file, task_text=it.task_text,
                                               reason="태스크 매칭 실패"))
                continue
            if it.progress is None:
                unmatched.append(UnmatchedItem(source_file=r.source_file, task_text=it.task_text,
                                               reason="진척률 추출 실패"))
                continue
            observations[it.task].append(Observation(
                task_id=it.task, progress=it.progress, status=it.status, as_of=r.period.end,
                report_type=r.report_type, source_file=r.source_file, author=r.author,
                confidence=it.confidence))
        for text in r.issues:
            issues.append(IssueNote(source_file=r.source_file, author=r.author, project=r.project,
                                    as_of=r.period.end, text=text))

    tasks: dict[str, TaskProgress] = {}
    for t in hr.tasks:
        obs = observations.get(t.task_id)
        if not obs:
            tasks[t.task_id] = TaskProgress(task_id=t.task_id, project_code=t.project_code,
                                            actual=t.baseline_progress, source="excel_baseline",
                                            as_of=t.baseline_date)
            continue
        latest_date = max(o.as_of for o in obs)
        same_day = sorted((o for o in obs if o.as_of == latest_date), key=lambda o: _rank(o, priority))
        chosen = same_day[0]
        conflicts = [Conflict(source_file=o.source_file, report_type=o.report_type, progress=o.progress)
                     for o in same_day[1:] if abs(o.progress - chosen.progress) >= CONFLICT_GAP]
        tasks[t.task_id] = TaskProgress(
            task_id=t.task_id, project_code=t.project_code, actual=chosen.progress, status=chosen.status,
            source="report", source_file=chosen.source_file, report_type=chosen.report_type,
            as_of=chosen.as_of, confidence=chosen.confidence, conflicts=conflicts, report_count=len(obs))

    return NormalizedResult(base_date=base_date, tasks=tasks,
                            submissions=_submissions(reports, base_date), unmatched=unmatched,
                            issues=issues)


def _rank(o: Observation, priority: Priority) -> tuple:
    if priority == "latest":
        return (-o.confidence, _TYPE_RANK["personal"][o.report_type])
    return (_TYPE_RANK[priority][o.report_type], -o.confidence)


def _submissions(reports: list[ParsedReport], base_date: date) -> list[Submission]:
    """보고 그룹(한 번이라도 제출한 작성자/프로젝트) × 관측된 주차 매트릭스. 빈 칸 = 미제출."""
    weekly = [r for r in reports if r.period.end <= base_date
              and r.report_type in (ReportType.PERSONAL_WEEKLY, ReportType.PM_WEEKLY)]
    weeks = sorted({(r.period.start, r.period.end) for r in weekly})
    out: list[Submission] = []
    for kind, rtype, key in (("personal_weekly", ReportType.PERSONAL_WEEKLY, "author"),
                             ("pm_weekly", ReportType.PM_WEEKLY, "project")):
        rows = [r for r in weekly if r.report_type == rtype]
        who_list = sorted({getattr(r, key) for r in rows if getattr(r, key)})
        index = {(getattr(r, key), r.period.start): r.source_file for r in rows}
        for who in who_list:
            for ws, we in weeks:
                out.append(Submission(kind=kind, who=who, week_start=ws, week_end=we,
                                      source_file=index.get((who, ws))))
    return out
