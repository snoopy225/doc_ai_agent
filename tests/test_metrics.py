"""진행도·포화도 계산과 파이프라인 end-to-end 테스트."""
from datetime import date
from pathlib import Path

import pytest

from core.config import ProgressConfig, SaturationConfig, load_config
from core.metrics.progress import planned_progress, project_metrics, task_metrics
from core.metrics.saturation import alerts, capacity_by_job, level_of, monthly_loads
from core.models import Allocation, Employee, HRData, Project, Task
from core.normalize import TaskProgress, NormalizedResult

ROOT = Path(__file__).resolve().parents[1]
BASE = date(2026, 12, 4)


def test_planned_progress():
    s, e = date(2026, 12, 1), date(2026, 12, 10)          # 10일짜리
    assert planned_progress(s, e, date(2026, 11, 30)) == 0
    assert planned_progress(s, e, date(2026, 12, 5)) == 0.5
    assert planned_progress(s, e, date(2027, 1, 1)) == 1


@pytest.mark.parametrize("mm,level", [(0.0, "여유"), (0.5, "여유"), (0.75, "적정"), (1.0, "적정"), (1.25, "과부하")])
def test_saturation_level(mm, level):
    assert level_of(mm, SaturationConfig()) == level


# --- 작은 가상 데이터로 지표 검증 ---------------------------------------------
@pytest.fixture
def mini():
    emp = [Employee(emp_id="E1", name="가", job="백엔드 개발", level="선임", team="T", hire_date=date(2020, 1, 1)),
           Employee(emp_id="E2", name="나", job="백엔드 개발", level="선임", team="T", hire_date=date(2020, 1, 1))]
    prj = [Project(code="P1", name="X", category="사내", start=date(2026, 11, 1), end=date(2026, 12, 31),
                   pm_id="E1", status="진행")]
    tasks = [Task(task_id="P1-T1", project_code="P1", name="a", assignee_id="E1", start=date(2026, 11, 1),
                  end=date(2026, 11, 30), weight=0.5),
             Task(task_id="P1-T2", project_code="P1", name="b", assignee_id="E2", start=date(2026, 12, 1),
                  end=date(2026, 12, 31), weight=0.5)]
    alloc = [Allocation(emp_id="E1", project_code="P1", month="2026-12", mm=1.0),
             Allocation(emp_id="E1", project_code="P1", month="2027-01", mm=0.25),
             Allocation(emp_id="E2", project_code="P1", month="2026-12", mm=0.5)]
    return HRData(employees=emp, projects=prj, tasks=tasks, allocations=alloc)


def _norm(actuals: dict[str, float]) -> NormalizedResult:
    return NormalizedResult(base_date=BASE, submissions=[], unmatched=[], issues=[], tasks={
        k: TaskProgress(task_id=k, project_code="P1", actual=v, source="report") for k, v in actuals.items()})


def test_task_and_project_flags(mini):
    cfg = ProgressConfig()
    tms = task_metrics(mini, _norm({"P1-T1": 0.6, "P1-T2": 0.1}), BASE, cfg)
    t1, t2 = tms
    assert t1.planned == 1.0 and t1.flag == "지연" and t1.slip_days == (BASE - date(2026, 11, 18)).days
    assert t2.planned == pytest.approx(4 / 31, abs=1e-3) and t2.flag == "정상"
    (pm,) = project_metrics(mini, tms, BASE, cfg)
    assert pm.planned == pytest.approx((1 + 4 / 31) / 2, abs=1e-3)
    assert pm.actual == pytest.approx(0.35) and pm.flag == "지연" and pm.slip_days > 0


def test_completed_project(mini):
    tms = task_metrics(mini, _norm({"P1-T1": 1.0, "P1-T2": 1.0}), BASE, ProgressConfig())
    assert project_metrics(mini, tms, BASE, ProgressConfig())[0].flag == "완료"


def test_saturation_alerts_and_capacity(mini):
    loads = monthly_loads(mini, SaturationConfig())
    assert {(l.emp_id, l.month): l.total_mm for l in loads}[("E2", "2027-01")] == 0.0   # 빈 달도 채움
    al = {(a.emp_id, a.level): a for a in alerts(loads, BASE)}
    assert al[("E1", "여유")].months == ["2027-01"]
    assert al[("E2", "여유")].consecutive == 2
    cap = {c.month: c for c in capacity_by_job(loads)}["2026-12"]
    assert cap.allocated_mm == 1.5 and cap.available_mm == 0.5 and cap.over_mm == 0


# --- 목업 데이터 end-to-end ---------------------------------------------------
@pytest.mark.skipif(not any((ROOT / "data/raw/hr").glob("*.xlsx")), reason="generate_mock_data.py 먼저 실행")
def test_pipeline_end_to_end(tmp_path):
    from core.pipeline import load_result, run

    cfg = load_config()
    cfg.llm.mode = "rule_only"
    cfg.paths.processed = tmp_path
    r = run(cfg)
    flags = {p.code: p.flag for p in r.projects}
    assert flags["P03"] == "지연" and flags["P04"] == "완료"
    assert r.kpi.people_over == 2 and r.kpi.people_under == 2
    assert {a.name for a in r.alerts if a.level == "과부하"} == {"이서연", "장하은"}
    assert load_result(tmp_path).kpi == r.kpi
    assert (tmp_path / "task_metrics.csv").exists()
