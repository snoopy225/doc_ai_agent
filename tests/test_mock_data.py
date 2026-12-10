"""목업 데이터 명세 정합성 검사 + 생성된 엑셀 왕복 확인."""
from collections import defaultdict
from pathlib import Path
import random

import pandas as pd
import pytest

from scripts import mock_spec as S
from scripts.generate_mock_data import build_hr, month_range

ROOT = Path(__file__).resolve().parents[1]
EXCEL = ROOT / "data/raw/hr/HR_프로젝트_인력분포_2026H2.xlsx"


@pytest.fixture(scope="module")
def hr():
    return build_hr(random.Random(42))[0]


def test_headcount_by_job(hr):
    jobs = defaultdict(int)
    for e in hr.employees:
        jobs[e.job] += 1
    assert jobs == {"AI에이전트 개발": 7, "백엔드 개발": 5, "프론트엔드 개발": 4, "PM": 2}


def test_wbs_weights_sum_to_one(hr):
    total = defaultdict(float)
    for t in hr.tasks:
        total[t.project_code] += t.weight
    assert all(abs(v - 1.0) < 1e-9 for v in total.values()), total


def test_tasks_within_project_period(hr):
    proj = {p.code: p for p in hr.projects}
    for t in hr.tasks:
        p = proj[t.project_code]
        assert p.start <= t.start <= t.end <= p.end, t.task_id


def test_assignee_has_allocation_during_task(hr):
    alloc = {(a.emp_id, a.project_code, a.month) for a in hr.allocations}
    for t in hr.tasks:
        months = month_range(f"{t.start:%Y-%m}", f"{t.end:%Y-%m}")
        assert any((t.assignee_id, t.project_code, m) in alloc for m in months), t.task_id


def test_saturation_scenarios(hr):
    load = defaultdict(float)
    for a in hr.allocations:
        if a.month == "2026-12":
            load[a.emp_id] += a.mm
    assert {e for e, v in load.items() if v > 1.0} == {"E002", "E009"}
    assert {e for e, v in load.items() if v < 0.75} == {"E006", "E015"}


@pytest.mark.skipif(not EXCEL.exists(), reason="generate_mock_data.py 먼저 실행")
def test_excel_roundtrip():
    sheets = pd.read_excel(EXCEL, sheet_name=None)
    assert list(sheets) == ["인력", "프로젝트", "WBS", "투입계획", "보고대상"]
    plan = sheets["투입계획"]
    values = plan[S.PLAN_MONTHS].stack().dropna()
    assert set(values.unique()) <= {0.25, 0.5, 0.75, 1.0}
