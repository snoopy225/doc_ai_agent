"""진행도 계산 — 계획(일정 경과) 대비 실적(보고 기반) 비교.

- 태스크 계획 진행도 = 시작~종료 기간 중 기준일까지 경과 비율 (0~1)
- 태스크 실적 진행도 = 정규화 결과(최신 보고 값, 없으면 엑셀 기준값)
- 프로젝트 진행도   = Σ(가중치 × 진행도) / Σ가중치  (계획·실적 각각)
- 차이(gap)         = 계획 − 실적 → warn_gap 이상 '주의', delay_gap 이상 '지연'
- 일정 편차(일)      = 실적만큼의 계획 진행도에 도달했어야 하는 날짜와 기준일의 차이
                      (Earned Schedule 방식, +면 늦음 / −면 앞섬)
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel

from core.config import ProgressConfig
from core.models import HRData, ParsedReport, Task, TaskStatus
from core.normalize import NormalizedResult, normalize

MIN_PLANNED_FOR_SPI = 0.05          # 착수 직후엔 분모가 작아 SPI가 왜곡되므로 표시 생략

TaskFlag = Literal["완료", "정상", "주의", "지연", "보류", "예정"]
ProjectFlag = Literal["완료", "정상", "주의", "지연", "착수전"]


class TaskMetric(BaseModel):
    task_id: str
    project_code: str
    name: str
    assignee_id: str
    assignee: str
    start: date
    end: date
    weight: float
    planned: float
    actual: float
    gap: float                          # 계획 − 실적 (+ 뒤처짐)
    slip_days: int | None               # + 늦음 / − 앞섬, 미착수·완료는 None
    flag: TaskFlag
    reported_status: TaskStatus | None
    source: str                         # report | excel_baseline
    source_file: str | None
    as_of: date | None
    conflicts: int


class ProjectMetric(BaseModel):
    code: str
    name: str
    category: str
    pm: str
    start: date
    end: date
    time_elapsed: float                 # 프로젝트 기간 경과율
    planned: float
    actual: float
    gap: float
    spi: float | None                   # 실적 / 계획 (일정 성과 지수, 참고용)
    slip_days: int | None
    flag: ProjectFlag
    n_tasks: int
    n_done: int
    n_delayed: int                      # 지연 + 보류 태스크 수
    n_warn: int


class ProgressPoint(BaseModel):
    as_of: date
    project_code: str
    planned: float
    actual: float


# ---------------------------------------------------------------------------
def planned_progress(start: date, end: date, on: date) -> float:
    if on < start:
        return 0.0
    total = (end - start).days + 1
    return min(1.0, ((on - start).days + 1) / total)


def _flag(gap: float, cfg: ProgressConfig) -> Literal["정상", "주의", "지연"]:
    if gap >= cfg.delay_gap - 1e-9:
        return "지연"
    if gap >= cfg.warn_gap - 1e-9:
        return "주의"
    return "정상"


def _task_slip(t: Task, actual: float, base: date) -> int | None:
    if actual <= 0 or actual >= 1:
        return None
    total = (t.end - t.start).days + 1
    reached = t.start + timedelta(days=round(actual * total) - 1)   # 계획상 이 진척률에 도달하는 날
    return (base - reached).days


def task_metrics(hr: HRData, norm: NormalizedResult, base: date, cfg: ProgressConfig) -> list[TaskMetric]:
    names = {e.emp_id: e.name for e in hr.employees}
    out = []
    for t in hr.tasks:
        tp = norm.tasks[t.task_id]
        planned = round(planned_progress(t.start, t.end, base), 4)
        actual = tp.actual
        gap = round(planned - actual, 4)
        if actual >= 1.0:
            flag: TaskFlag = "완료"
        elif tp.status == TaskStatus.ON_HOLD:
            flag = "보류"
        elif planned == 0 and actual == 0:
            flag = "예정"
        else:
            flag = _flag(gap, cfg)
        out.append(TaskMetric(
            task_id=t.task_id, project_code=t.project_code, name=t.name, assignee_id=t.assignee_id,
            assignee=names.get(t.assignee_id, t.assignee_id), start=t.start, end=t.end, weight=t.weight,
            planned=planned, actual=actual, gap=gap, slip_days=_task_slip(t, actual, base), flag=flag,
            reported_status=tp.status, source=tp.source, source_file=tp.source_file, as_of=tp.as_of,
            conflicts=len(tp.conflicts)))
    return out


def _weighted(tasks: list[Task], fn) -> float:
    w = sum(t.weight for t in tasks)
    return sum(t.weight * fn(t) for t in tasks) / w if w else 0.0


def _project_slip(tasks: list[Task], actual: float, base: date, p_start: date, p_end: date) -> int | None:
    """프로젝트 계획 진행도가 실적에 처음 도달하는 날짜 → 기준일과의 차이(일)."""
    if actual <= 0 or actual >= 1:
        return None
    d = p_start
    while d <= p_end:
        if _weighted(tasks, lambda t: planned_progress(t.start, t.end, d)) >= actual - 1e-9:
            return (base - d).days
        d += timedelta(days=1)
    return None


def project_metrics(hr: HRData, tms: list[TaskMetric], base: date, cfg: ProgressConfig) -> list[ProjectMetric]:
    names = {e.emp_id: e.name for e in hr.employees}
    tm_by_id = {m.task_id: m for m in tms}
    out = []
    for p in hr.projects:
        tasks = [t for t in hr.tasks if t.project_code == p.code]
        ms = [tm_by_id[t.task_id] for t in tasks]
        planned = round(_weighted(tasks, lambda t: tm_by_id[t.task_id].planned), 4)
        actual = round(_weighted(tasks, lambda t: tm_by_id[t.task_id].actual), 4)
        gap = round(planned - actual, 4)
        if actual >= 1 - 1e-9:
            flag: ProjectFlag = "완료"
        elif base < p.start:
            flag = "착수전"
        else:
            flag = _flag(gap, cfg)
        out.append(ProjectMetric(
            code=p.code, name=p.name, category=p.category, pm=names.get(p.pm_id, p.pm_id),
            start=p.start, end=p.end, time_elapsed=round(planned_progress(p.start, p.end, base), 4),
            planned=planned, actual=actual, gap=gap,
            spi=round(actual / planned, 3) if planned >= MIN_PLANNED_FOR_SPI else None,
            slip_days=_project_slip(tasks, actual, base, p.start, p.end), flag=flag,
            n_tasks=len(ms), n_done=sum(m.flag == "완료" for m in ms),
            n_delayed=sum(m.flag in ("지연", "보류") for m in ms), n_warn=sum(m.flag == "주의" for m in ms)))
    return out


def progress_history(reports: list[ParsedReport], hr: HRData, dates: list[date],
                     priority: str = "personal") -> list[ProgressPoint]:
    """주차별 프로젝트 계획/실적 추이 (각 시점까지의 보고만 반영해 다시 정규화)."""
    out = []
    for d in sorted(set(dates)):
        norm = normalize(reports, hr, d, priority)
        for p in hr.projects:
            tasks = [t for t in hr.tasks if t.project_code == p.code]
            out.append(ProgressPoint(
                as_of=d, project_code=p.code,
                planned=round(_weighted(tasks, lambda t: planned_progress(t.start, t.end, d)), 4),
                actual=round(_weighted(tasks, lambda t: norm.tasks[t.task_id].actual), 4)))
    return out
