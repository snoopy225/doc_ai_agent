"""인원별 업무 포화도 — 투입계획(M/M) 월별 합계 기준.

등급: 합계 < low → 여유 / low ≤ 합계 ≤ high → 적정 / 합계 > high → 과부하 (config.saturation)
투입이 전혀 없는 달도 0.0(여유)으로 채워 히트맵에 빈칸이 없도록 한다.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Literal

from pydantic import BaseModel

from core.config import SaturationConfig
from core.models import HRData

Level = Literal["여유", "적정", "과부하"]


class MonthlyLoad(BaseModel):
    emp_id: str
    name: str
    job: str
    team: str
    month: str                          # YYYY-MM
    total_mm: float
    level: Level
    by_project: dict[str, float]


class SaturationAlert(BaseModel):
    emp_id: str
    name: str
    job: str
    level: Level
    months: list[str]                   # 해당 등급인 달 (기준월~예측 구간)
    peak_mm: float
    consecutive: int                    # 기준월부터 연속된 개월 수


class CapacityByJob(BaseModel):
    month: str
    job: str
    headcount: int
    allocated_mm: float
    available_mm: float                 # Σ max(0, 1.0 − 개인 합계)
    over_mm: float                      # Σ max(0, 개인 합계 − 1.0)


def level_of(mm: float, cfg: SaturationConfig) -> Level:
    if mm > cfg.high + 1e-9:
        return "과부하"
    if mm < cfg.low - 1e-9:
        return "여유"
    return "적정"


def plan_months(hr: HRData) -> list[str]:
    months = {a.month for a in hr.allocations}
    for p in hr.projects:                                  # 프로젝트 기간 전체를 덮도록
        y, m = p.start.year, p.start.month
        while (y, m) <= (p.end.year, p.end.month):
            months.add(f"{y}-{m:02d}")
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return sorted(months)


def monthly_loads(hr: HRData, cfg: SaturationConfig) -> list[MonthlyLoad]:
    grid: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for a in hr.allocations:
        grid[(a.emp_id, a.month)][a.project_code] += a.mm
    out = []
    for e in hr.employees:
        for m in plan_months(hr):
            by_p = dict(grid.get((e.emp_id, m), {}))
            total = round(sum(by_p.values()), 4)
            out.append(MonthlyLoad(emp_id=e.emp_id, name=e.name, job=e.job, team=e.team, month=m,
                                   total_mm=total, level=level_of(total, cfg), by_project=by_p))
    return out


def alerts(loads: list[MonthlyLoad], base: date, horizon: int = 3) -> list[SaturationAlert]:
    """기준월 포함 horizon+1개월 안에 과부하/여유가 있는 인원 (사전 감지용)."""
    base_m = f"{base:%Y-%m}"
    months = sorted({l.month for l in loads if l.month >= base_m})[: horizon + 1]
    by_emp: dict[str, list[MonthlyLoad]] = defaultdict(list)
    for l in loads:
        if l.month in months:
            by_emp[l.emp_id].append(l)
    out = []
    for emp_id, ls in by_emp.items():
        ls.sort(key=lambda l: l.month)
        for level in ("과부하", "여유"):
            hit = [l for l in ls if l.level == level]
            if not hit:
                continue
            consecutive = 0
            for l in ls:
                if l.level != level:
                    break
                consecutive += 1
            peak = max(l.total_mm for l in hit) if level == "과부하" else min(l.total_mm for l in hit)
            out.append(SaturationAlert(emp_id=emp_id, name=ls[0].name, job=ls[0].job, level=level,
                                       months=[l.month for l in hit], peak_mm=peak, consecutive=consecutive))
    # 과부하 먼저, 그 안에서 기준월부터 연속 기간이 긴 순
    return sorted(out, key=lambda a: (a.level != "과부하", -a.consecutive, a.months[0], -a.peak_mm))


def capacity_by_job(loads: list[MonthlyLoad]) -> list[CapacityByJob]:
    agg: dict[tuple[str, str], list[float]] = defaultdict(list)
    for l in loads:
        agg[(l.month, l.job)].append(l.total_mm)
    return [CapacityByJob(month=m, job=j, headcount=len(v), allocated_mm=round(sum(v), 2),
                          available_mm=round(sum(max(0.0, 1 - x) for x in v), 2),
                          over_mm=round(sum(max(0.0, x - 1) for x in v), 2))
            for (m, j), v in sorted(agg.items())]
