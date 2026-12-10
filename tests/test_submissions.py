"""주간보고 제출 현황: 주차별 제출 대상(보고대상 시트 또는 투입 기준) ↔ 실제 제출 대조."""
from datetime import date

import pandas as pd
import pytest

from core.ingest.excel_loader import ExcelFormatError, _report_targets
from core.models import Allocation, Employee, HRData, ParsedReport, Period, Project, ReportTarget, ReportType
from core.normalize import report_weeks, submissions

BASE = date(2026, 12, 4)
W1, W2 = (date(2026, 11, 23), date(2026, 11, 27)), (date(2026, 11, 30), date(2026, 12, 4))


def emp(i, name):
    return Employee(emp_id=i, name=name, job="백엔드 개발", level="선임", team="T", hire_date=date(2020, 1, 1))


@pytest.fixture
def hr():
    return HRData(
        employees=[emp("E1", "가"), emp("E2", "나"), emp("E3", "다"), emp("E9", "피엠")],
        projects=[Project(code="P01", name="A", category="외부 고객", start=date(2026, 7, 1), end=date(2026, 12, 31),
                          pm_id="E9", status="진행"),
                  Project(code="P02", name="B", category="사내", start=date(2026, 12, 1), end=date(2027, 3, 31),
                          pm_id="E9", status="착수")],
        tasks=[], allocations=[Allocation(emp_id="E1", project_code="P01", month="2026-11", mm=0.5),
                               Allocation(emp_id="E1", project_code="P01", month="2026-12", mm=0.5),
                               Allocation(emp_id="E2", project_code="P01", month="2026-12", mm=0.5)])


def rep(kind, who, week, fname):
    return ParsedReport(source_file=fname, report_type=kind, period=Period(start=week[0], end=week[1]),
                        author=who if kind == ReportType.PERSONAL_WEEKLY else None,
                        project=who if kind == ReportType.PM_WEEKLY else None)


def table(subs):
    return {(s.kind[:2], s.who, s.week_end.day): ("-" if s.source_file is None else ("O" if s.expected else "X"))
            for s in subs}


def test_weeks_include_gaps_and_stop_at_base():
    reports = [rep(ReportType.PERSONAL_WEEKLY, "가", (date(2026, 11, 9), date(2026, 11, 13)), "a")]
    assert [w[1].day for w in report_weeks(reports, BASE)] == [13, 20, 27, 4]          # 아무도 안 낸 주도 포함
    assert report_weeks(reports, date(2026, 12, 3)) == report_weeks(reports, BASE)[:3]  # 금요일 전이면 그 주 제외


def test_roster_sheet_catches_never_submitted(hr):
    hr.report_targets = [ReportTarget(kind="personal_weekly", emp_id="E1"),
                         ReportTarget(kind="personal_weekly", emp_id="E3"),                 # 한 번도 안 냄
                         ReportTarget(kind="personal_weekly", emp_id="E2", start=date(2026, 12, 1)),  # 12월부터 대상
                         ReportTarget(kind="pm_weekly", project_code="P01", emp_id="E9")]
    reports = [rep(ReportType.PERSONAL_WEEKLY, "가", W1, "a1"), rep(ReportType.PERSONAL_WEEKLY, "가", W2, "a2"),
               rep(ReportType.PERSONAL_WEEKLY, "나", W1, "b1"),       # 대상 기간 전 제출 → 대상 외
               rep(ReportType.PM_WEEKLY, "P01", W2, "p2")]
    t = table(submissions(reports, hr, BASE))
    assert t[("pe", "다", 27)] == "-" and t[("pe", "다", 4)] == "-"
    assert t[("pe", "나", 27)] == "X" and t[("pe", "나", 4)] == "-"
    assert t[("pm", "P01", 27)] == "-" and t[("pm", "P01", 4)] == "O"
    assert ("pm", "P02", 4) not in t                                    # 시트에 없는 프로젝트는 대상 아님


def test_fallback_uses_allocation_and_project_period(hr):
    assert hr.report_targets is None
    reports = [rep(ReportType.PERSONAL_WEEKLY, "가", W1, "a1")]
    t = table(submissions(reports, hr, BASE))
    assert t[("pe", "가", 27)] == "O" and t[("pe", "가", 4)] == "-"
    assert ("pe", "나", 27) not in t and t[("pe", "나", 4)] == "-"     # 12월 투입부터 대상 (11/30 주는 12월에 걸침)
    assert ("pe", "다", 4) not in t                                     # 투입 없음 → 대상 아님
    assert ("pm", "P02", 27) not in t and t[("pm", "P02", 4)] == "-"   # 12/1 시작 프로젝트


def test_report_target_sheet_parsing():
    ids = {"홍길동": "E1", "E1": "E1"}

    def emp_id_of(v):
        return ids[str(v)]
    df = pd.DataFrame([{"보고종류": "개인 주간보고", "이름": "홍길동", "종료일": "2026-12-31", "비고": "휴직 예정"},
                       {"보고종류": "PM 주간보고", "프로젝트코드": "P01"}])
    out = _report_targets(df, emp_id_of, {"P01"})
    assert out[0].kind == "personal_weekly" and out[0].emp_id == "E1" and out[0].end == date(2026, 12, 31)
    assert out[1].kind == "pm_weekly" and out[1].project_code == "P01"
    with pytest.raises(ExcelFormatError, match="3행"):
        _report_targets(pd.DataFrame([{"보고종류": "개인 주간보고", "이름": "홍길동"},
                                      {"보고종류": "PM 주간보고", "프로젝트코드": "P99"}]), emp_id_of, {"P01"})
    with pytest.raises(ExcelFormatError, match="보고종류"):
        _report_targets(pd.DataFrame([{"보고종류": "월간보고", "이름": "홍길동"}]), emp_id_of, {"P01"})
