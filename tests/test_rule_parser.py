"""규칙 파서·매처·정규화 단위 테스트 (생성된 목업 엑셀 필요)."""
from datetime import date, datetime
from pathlib import Path

import pytest

from core.ingest.excel_loader import load_hr
from core.ingest.report_loader import RawReport
from core.models import ParsedReport, Period, ReportItem, ReportType, TaskStatus
from core.normalize import normalize
from core.parse.matcher import Matcher
from core.parse.rule_parser import parse_progress, parse_report, parse_status

ROOT = Path(__file__).resolve().parents[1]
EXCEL_DIR = ROOT / "data/raw/hr"
pytestmark = pytest.mark.skipif(not any(EXCEL_DIR.glob("*.xlsx")), reason="generate_mock_data.py 먼저 실행")


@pytest.fixture(scope="module")
def hr():
    return load_hr(EXCEL_DIR, date(2026, 12, 4))


@pytest.fixture(scope="module")
def matcher(hr):
    return Matcher(hr)


def raw(text: str, name: str = "test.txt") -> RawReport:
    return RawReport(path=Path(name), text=text, sha256="x", modified=datetime.now())


# --- 엑셀 로더 ----------------------------------------------------------------
def test_excel_loader(hr):
    assert len(hr.employees) == 18 and len(hr.projects) == 6 and len(hr.tasks) == 42
    t = next(t for t in hr.tasks if t.task_id == "P01-T03")
    assert t.assignee_id == "E002" and t.baseline_date == date(2026, 10, 31)
    assert all(a.mm in (0.25, 0.5, 0.75, 1.0) for a in hr.allocations)


# --- 진척 표현 ----------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("진척 80% → 90%", 0.9), ("진척률 45%", 0.45), ("마무리 완료(100%)", 1.0), ("개발 완료", 1.0),
    ("약 절반 정도 진행", 0.5), ("거의 마무리 단계", 0.9), ("착수 준비 중", 0.0), ("미착수", 0.0),
    ("이번 주 착수 (진척 10%)", 0.1), ("관련 기능 구현 중", None),
])
def test_parse_progress(text, expected):
    assert parse_progress(text)[0] == expected


def test_parse_status():
    assert parse_status("착수 준비 중, 리소스 부족으로 진행 더딤", 0.0) == TaskStatus.DELAYED
    assert parse_status("고객사 스펙 확정 대기로 작업 보류", 0.15) == TaskStatus.ON_HOLD
    assert parse_status("진척률 100%", 1.0) == TaskStatus.DONE


# --- 매칭 ---------------------------------------------------------------------
@pytest.mark.parametrize("ref,code", [("P03", "P03"), ("상담 플랫폼", "P03"), ("설비 이상탐지", "P01"),
                                      ("문서 RAG", "P02"), ("공정 수집 API", "P05"), ("에이전트 SDK", "P06")])
def test_project_alias(matcher, ref, code):
    assert matcher.project(ref).id == code


def test_task_alias_prefers_author(matcher):
    period = (date(2026, 11, 30), date(2026, 12, 4))
    assert matcher.task("권한·보안 검토", "P02", "E003", period).id == "P02-T06"
    assert matcher.task("통합테스트", "P01", None, period).id == "P01-T07"
    assert matcher.task("라우팅 에이전트", None, "E002", period).id == "P03-T03"


# --- 문서 파싱 ----------------------------------------------------------------
def test_personal_weekly_free_form(matcher):
    r = parse_report(raw(
        "제목: [주간보고] 2026.11.30 ~ 12.04 / 이서연(AI플랫폼팀)\n\n"
        "1. 금주 실적\n"
        " - 설비 이상탐지 - 에이전트 툴 연동 : 진척 90% → 100%, 산출물 정리\n"
        " - [상담 플랫폼] 라우팅 에이전트 : 약 절반 정도 진행\n\n"
        "2. 차주 계획\n - [P01] 고객사 배포 및 안정화 착수\n\n"
        "3. 이슈/요청사항\n - 백엔드 지원 요청\n"), matcher)
    assert r.report_type == ReportType.PERSONAL_WEEKLY and r.author == "이서연"
    assert r.period == Period(start=date(2026, 11, 30), end=date(2026, 12, 4))
    got = {i.task: i.progress for i in r.items}
    assert got == {"P01-T05": 1.0, "P03-T03": 0.5}
    assert r.issues == ["백엔드 지원 요청"] and r.requests == ["백엔드 지원 요청"]


def test_pm_table_and_mail_signoff_ignored(matcher):
    r = parse_report(raw(
        "[PM 주간보고] P03 고객 상담 멀티에이전트 플랫폼\n보고기간: 2026.11.30 ~ 2026.12.04\n작성자: 송현아 (PM)\n"
        "■ 태스크 현황\n태스크ID 태스크명 담당 진척률 상태 리스크\n"
        "P03-T05 상담 이력·CRM 연동 API 개발 오건우 15% 보류 외부 의존\n"
        "P03-T01 | 요구사항 분석 | 정하준 | 100% | 완료 | -\n"
        "■ 이슈 및 리스크\n - CRM 스펙 확정 지연\n감사합니다.\n■ 총평\n지연 누적.\n", "PM.pdf"), matcher)
    assert r.report_type == ReportType.PM_WEEKLY and r.project == "P03" and r.author == "송현아"
    assert [(i.task, i.progress, i.status) for i in r.items] == [
        ("P03-T05", 0.15, TaskStatus.ON_HOLD), ("P03-T01", 1.0, TaskStatus.DONE)]
    assert r.issues == ["CRM 스펙 확정 지연"] and r.summary == "지연 누적."


def test_unparsed_free_text_lowers_confidence(matcher):
    r = parse_report(raw("제목: [주간보고] 2026.11.09 ~ 11.13 / 최지우(AI플랫폼팀)\n1. 금주 실적\n"
                         " - [P02] 검색 API 운영 이슈 대응 지원\n2. 차주 계획\n - 없음\n"), matcher)
    assert r.items == [] and r.confidence < 0.7


# --- 정규화 -------------------------------------------------------------------
def _rep(rtype, end, task, progress, author="이서연", name=None):
    return ParsedReport(source_file=name or f"{rtype.value}_{end}", report_type=rtype, author=author,
                        project="P01" if rtype == ReportType.PM_WEEKLY else None,
                        period=Period(start=end, end=end), items=[ReportItem(task=task, progress=progress)])


def test_normalize_priority_and_baseline(hr):
    reps = [_rep(ReportType.PERSONAL_WEEKLY, date(2026, 11, 27), "P01-T05", 0.8),
            _rep(ReportType.PERSONAL_WEEKLY, date(2026, 12, 4), "P01-T05", 1.0),
            _rep(ReportType.PM_WEEKLY, date(2026, 12, 4), "P01-T05", 0.9, author="송현아"),
            _rep(ReportType.PERSONAL_WEEKLY, date(2026, 12, 11), "P01-T07", 0.9)]   # 기준일 이후 → 무시
    base = date(2026, 12, 4)
    n = normalize(reps, hr, base, "personal")
    assert n.tasks["P01-T05"].actual == 1.0 and len(n.tasks["P01-T05"].conflicts) == 1
    assert normalize(reps, hr, base, "pm").tasks["P01-T05"].actual == 0.9
    t07 = next(t for t in hr.tasks if t.task_id == "P01-T07")
    assert n.tasks["P01-T07"].source == "excel_baseline" and n.tasks["P01-T07"].actual == t07.baseline_progress


# --- 형식 이탈 보고서: 읽지 못하면 '실적 없음'으로 단정하지 않고 LLM 재처리 대상이 되어야 함 ------------
def test_prose_report_is_low_confidence(matcher):
    text = ("From: 윤시우 <e008@example.com>\nDate: 2026.12.04(금) 18:10\nSubject: 이번주 보고\n\n"
            "팀장님 이번 주는 공정 수집 API 쪽 일만 했습니다. 재설계는 사실상 끝나서 95% 정도입니다.\n"
            "고객사 요청으로 실시간 API 일정에 영향이 있을 수 있습니다.\n\n윤시우 드림\n")
    p = parse_report(raw(text, "주간보고_윤시우_20261204.txt"), matcher)
    assert not p.items and p.confidence < 0.7


def test_unrecognized_heading_bullets_are_low_confidence(matcher):
    text = ("From: 오건우 <e012@example.com>\nSubject: [주간] 오건우\n\n금주\n- 상담 플랫폼 CRM 연동 API: 15프로 정도\n"
            "차주\n- 인증부 마무리\n이슈\n- 샌드박스 불안정\n")
    p = parse_report(raw(text, "주간보고_오건우_20261204.txt"), matcher)
    assert p.confidence < 0.7


def test_empty_week_stays_confident(matcher):
    text = ("From: 최지우 <e004@example.com>\nSubject: [주간보고] 최지우 2026.11.30 ~ 12.04\n\n"
            "팀장님, 금주 주간보고 드립니다.\n\n1. 금주 실적\n - 없음\n\n2. 차주 계획\n - 특이사항 없음\n\n"
            "감사합니다.\n최지우 드림\n")
    p = parse_report(raw(text, "주간보고_최지우_20261204.txt"), matcher)
    assert not p.items and p.confidence >= 0.7
