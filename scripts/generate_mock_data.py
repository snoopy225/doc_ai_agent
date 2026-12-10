"""목업 데이터 생성기.

산출물
- data/raw/hr/HR_프로젝트_인력분포_2026H2.xlsx   (인력 / 프로젝트 / WBS / 투입계획)
- data/raw/reports/*.txt, *.pdf                  (개인 주간·일일보고, PM 주간보고)
- data/mock_truth/report_truth.json              (보고서별 정답값 → 파서 정확도 평가용)
- data/mock_truth/task_truth.json                (기준일 기준 태스크별 실제 진척률)

실행:  .venv\\Scripts\\python scripts\\generate_mock_data.py [--seed 42] [--font <ttf 경로>]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from openpyxl import Workbook                                           # noqa: E402
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: E402
from openpyxl.utils import get_column_letter                            # noqa: E402
from openpyxl.worksheet.datavalidation import DataValidation            # noqa: E402

from core.config import load_config                                     # noqa: E402
from core.models import Allocation, Employee, HRData, Project, ReportTarget, Task     # noqa: E402
from scripts import mock_spec as S                                      # noqa: E402

WEEKDAY_KO = "월화수목금토일"
FONT_CANDIDATES = [
    Path("C:/Windows/Fonts/malgun.ttf"),
    Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
    Path("/Library/Fonts/NanumGothic.ttf"),
]


# ---------------------------------------------------------------------------
# 1. 정형 데이터 구성
# ---------------------------------------------------------------------------
def d(s: str) -> date:
    return date.fromisoformat(s)


def month_range(start: str, end: str) -> list[str]:
    return [m for m in S.PLAN_MONTHS if start <= m <= end]


def planned_progress(task: Task, on: date) -> float:
    """계획 진척률: 일정 경과 비율 (시작일 0, 종료일 1)."""
    if on < task.start:
        return 0.0
    total = (task.end - task.start).days + 1
    return min(1.0, ((on - task.start).days + 1) / total)


def round5(x: float) -> float:
    return round(round(x * 20) / 20, 2)


class Truth:
    """실제 진척률(정답) 모델: 계획을 프로젝트 지연일 + 태스크 편차만큼 밀어서 계산."""

    def __init__(self, tasks: list[Task], rng: random.Random):
        self.tasks = {t.task_id: t for t in tasks}
        self.lag = {t.task_id: S.PROJECT_LAG_DAYS[t.project_code]
                    + rng.randint(-S.TASK_JITTER_DAYS, S.TASK_JITTER_DAYS) for t in tasks}

    def actual(self, task_id: str, on: date) -> float:
        t = self.tasks[task_id]
        return round5(planned_progress(t, on - timedelta(days=self.lag[task_id])))


def build_hr(rng: random.Random) -> tuple[HRData, Truth]:
    employees = [Employee(emp_id=e, name=n, job=j, level=lv, team=tm, hire_date=d(h))
                 for e, n, j, lv, tm, h in S.EMPLOYEES]
    projects = [Project(code=c, name=n, category=cat, start=d(s), end=d(e), pm_id=pm, status=st)
                for c, n, cat, s, e, pm, st, _ in S.PROJECTS]
    tasks = [Task(task_id=tid, project_code=tid[:3], name=n, assignee_id=a,
                  start=d(s), end=d(e), weight=w) for tid, n, a, s, e, w, _ in S.WBS]
    truth = Truth(tasks, rng)
    for t in tasks:                                     # 엑셀 '진척률(10/31 기준)'
        t.baseline_progress = truth.actual(t.task_id, S.BASELINE_DATE)
        t.baseline_date = S.BASELINE_DATE
    allocations = [Allocation(emp_id=e, project_code=p, month=m, mm=mm)
                   for e, p, ms, me, mm in S.ALLOCATION_BLOCKS for m in month_range(ms, me)]
    pm_of = {p.code: p.pm_id for p in projects}
    targets = ([ReportTarget(kind="personal_weekly", emp_id=e) for e in S.PERSONAL_TARGETS]
               + [ReportTarget(kind="pm_weekly", emp_id=pm_of[c], project_code=c, note="외부 고객 프로젝트")
                  for c in S.PM_REPORTS])
    return HRData(employees=employees, projects=projects, tasks=tasks, allocations=allocations,
                  report_targets=targets), truth


# ---------------------------------------------------------------------------
# 2. 엑셀 출력
# ---------------------------------------------------------------------------
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _write_sheet(ws, header: list[str], rows: list[list], widths: list[int]) -> None:
    ws.append(header)
    for r in rows:
        ws.append(r)
    for c, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(c)].width = w
    for cell in ws[1]:
        cell.fill, cell.font, cell.alignment = HEADER_FILL, HEADER_FONT, Alignment(horizontal="center")
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=len(header)):
        for cell in row:
            cell.border = BORDER
    ws.freeze_panes = "A2"


def write_excel(hr: HRData, path: Path) -> None:
    names = {e.emp_id: e.name for e in hr.employees}
    wb = Workbook()

    ws = wb.active
    ws.title = "인력"
    _write_sheet(ws, ["사번", "이름", "직무", "직급", "소속팀", "입사일"],
                 [[e.emp_id, e.name, e.job, e.level, e.team, e.hire_date] for e in hr.employees],
                 [8, 10, 18, 8, 18, 12])

    ws = wb.create_sheet("프로젝트")
    _write_sheet(ws, ["코드", "프로젝트명", "구분", "시작일", "종료일", "PM", "상태"],
                 [[p.code, p.name, p.category, p.start, p.end, names[p.pm_id], p.status] for p in hr.projects],
                 [8, 32, 12, 12, 12, 10, 8])

    ws = wb.create_sheet("WBS")
    base = S.BASELINE_DATE
    _write_sheet(ws, ["프로젝트코드", "태스크ID", "태스크명", "담당자", "시작일", "종료일", "가중치",
                      f"진척률({base.month}/{base.day} 기준)"],
                 [[t.project_code, t.task_id, t.name, names[t.assignee_id], t.start, t.end, t.weight,
                   t.baseline_progress] for t in hr.tasks],
                 [12, 10, 34, 10, 12, 12, 8, 18])
    for row in ws.iter_rows(min_row=2, min_col=8, max_col=8):
        row[0].number_format = "0%"

    # 투입계획: 사번×프로젝트 행, 월 열
    ws = wb.create_sheet("투입계획")
    grid: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for a in hr.allocations:
        grid[(a.emp_id, a.project_code)][a.month] = a.mm
    rows = [[e, names[e], p] + [grid[(e, p)].get(m) for m in S.PLAN_MONTHS]
            for (e, p) in sorted(grid)]
    _write_sheet(ws, ["사번", "이름", "프로젝트코드"] + S.PLAN_MONTHS, rows, [8, 10, 12] + [9] * len(S.PLAN_MONTHS))
    first, last = get_column_letter(4), get_column_letter(3 + len(S.PLAN_MONTHS))
    for row in ws.iter_rows(min_row=2, min_col=4):
        for cell in row:
            cell.number_format = "0.00"
            cell.alignment = Alignment(horizontal="center")
    dv = DataValidation(type="list", formula1='"0.25,0.5,0.75,1"', allow_blank=True,
                        error="M/M은 0.25 / 0.5 / 0.75 / 1.0 중에서 입력하세요.", showErrorMessage=True)
    ws.add_data_validation(dv)
    dv.add(f"{first}2:{last}{ws.max_row + 50}")
    ws.freeze_panes = "D2"

    # 보고대상: 주간보고 제출 대상 (기간은 비우면 계속)
    ws = wb.create_sheet("보고대상")
    kind_label = {"personal_weekly": "개인 주간보고", "pm_weekly": "PM 주간보고"}
    _write_sheet(ws, ["보고종류", "사번", "이름", "프로젝트코드", "시작일", "종료일", "비고"],
                 [[kind_label[t.kind], t.emp_id, names.get(t.emp_id, ""), t.project_code, t.start, t.end, t.note]
                  for t in hr.report_targets or []],
                 [14, 8, 10, 12, 12, 12, 24])

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


# ---------------------------------------------------------------------------
# 3. 보고서 문장 생성 (반정형 + 자유서술 혼합)
# ---------------------------------------------------------------------------
PROJ_NAME = {c: n for c, n, *_ in S.PROJECTS}
PROJ_ALIAS = {c: a for c, *_, a in S.PROJECTS}
TASK_ALIAS = {tid: alias for tid, *_, alias in S.WBS}
TEAM = {e: tm for e, _, _, _, tm, _ in S.EMPLOYEES}


def fmt_date(x: date, with_dow: bool = False) -> str:
    s = f"{x.year}.{x.month:02d}.{x.day:02d}"
    return f"{s}({WEEKDAY_KO[x.weekday()]})" if with_dow else s


def pct(x: float) -> int:
    return int(round(x * 100))


def project_ref(code: str, rng: random.Random) -> str:
    """프로젝트 표기: [P01] / [설비 이상탐지] / 설비 이상탐지 - (코드 없음)."""
    r = rng.random()
    if r < 0.55:
        return f"[{code}]"
    alias = rng.choice(PROJ_ALIAS[code])
    return f"[{alias}]" if r < 0.8 else f"{alias} -"


def progress_phrase(p: float, prev: float | None, rng: random.Random) -> str:
    """진척률 표현을 다양하게: 숫자 / 변화량 / 자연어."""
    if p >= 1.0:
        return rng.choice(["완료", "개발 완료", "마무리 완료(100%)"])
    if p == 0:
        return rng.choice(["미착수", "착수 준비 중"])
    r = rng.random()
    if p <= 0.1 and r < 0.6:
        return rng.choice([f"이번 주 착수 (진척 {pct(p)}%)", "착수"])
    if 0.45 <= p <= 0.55 and r < 0.6:
        return rng.choice(["약 절반 정도 진행", "절반가량 진행됨"])
    if 0.85 <= p < 1.0 and r < 0.5:
        return rng.choice(["거의 마무리 단계", "마무리 작업 중"])
    if prev is not None and prev < p and r < 0.75:
        return f"진척 {pct(prev)}% → {pct(p)}%"
    return rng.choice([f"진척률 {pct(p)}%", f"{pct(p)}% 진행", f"진행률 {pct(p)}%"])


def task_label(task: Task, rng: random.Random) -> str:
    return task.name if rng.random() < 0.5 else TASK_ALIAS[task.task_id]


def status_of(task: Task, actual: float, on: date, week: str | None) -> str:
    if week and (task.task_id, week) in S.STATUS_OVERRIDES:
        return S.STATUS_OVERRIDES[(task.task_id, week)]
    if actual >= 1.0:
        return "완료"
    if actual == 0 and planned_progress(task, on) == 0:
        return "미착수"
    if planned_progress(task, on) - actual >= 0.15:
        return "지연"
    return "진행"


DETAIL_PHRASES = {
    "진행": ["관련 기능 구현 중", "단위 테스트 병행", "코드 리뷰 반영", "주요 로직 개발 진행"],
    "지연": ["선행 작업 지연으로 일정 순연", "리소스 부족으로 진행 더딤"],
    "보류": ["고객사 스펙 확정 대기로 작업 보류"],
    "완료": ["산출물 정리 및 공유 완료"],
}


def stated_status(status: str, progress: float, explicit_detail: bool) -> str:
    """보고서 '원문에 드러난' 상태 (정답 라벨용).

    계획 대비 지연 여부는 진행도 계산(Day 3)이 판단할 일이므로, 원문에 지연·보류 문구가
    없으면 진척률로 드러나는 상태(미착수/진행/완료)만 정답으로 기록한다.
    """
    if status in ("지연", "보류") and explicit_detail:
        return status
    if progress >= 1.0:
        return "완료"
    return "미착수" if progress == 0 else "진행"


SUPPORT_LINES = {   # 담당 태스크가 없는 주에 쓰는 자유서술 (규칙 파서가 못 읽음 → hybrid LLM 대상)
    "E004": "[P02] 검색 API 운영 이슈 대응 및 시범 운영 사전 준비 지원",
}


class ReportWriter:
    def __init__(self, hr: HRData, truth: Truth, out_dir: Path, rng: random.Random, font: Path | None):
        self.hr, self.truth, self.out, self.rng, self.font = hr, truth, out_dir, rng, font
        self.names = {e.emp_id: e.name for e in hr.employees}
        self.records: list[dict] = []                  # 정답값 (report_truth.json)
        self.reported_done: set[str] = set()           # 개인 보고에서 '완료'로 보고된 태스크
        out_dir.mkdir(parents=True, exist_ok=True)

    def tasks_of(self, emp_id: str) -> list[Task]:
        return [t for t in self.hr.tasks if t.assignee_id == emp_id]

    def reportable(self, t: Task, start: date, end: date) -> bool:
        """개인 보고 대상: 기간 내 시작 + 아직 '완료'로 보고하지 않음 + 엑셀 기준값으로도 미완료."""
        if t.start > end or t.task_id in self.reported_done:
            return False
        return t.baseline_progress < 1.0 or self.truth.actual(t.task_id, start - timedelta(days=1)) < 1.0

    # --- 개인 주간보고 --------------------------------------------------------
    def personal_weekly(self, emp: str, week: str, start: date, end: date) -> None:
        rng, name = self.rng, self.names[emp]
        done_lines, plan_lines, truth_items = [], [], []
        for t in self.tasks_of(emp):
            if not self.reportable(t, start, end):
                continue
            cur = self.truth.actual(t.task_id, end)
            prev = self.truth.actual(t.task_id, start - timedelta(days=3))
            st = status_of(t, cur, end, week)
            if st == "미착수":
                continue
            phrase = progress_phrase(cur, prev, rng)
            with_detail = cur > 0 or st in ("지연", "보류")    # 0%인데 '개발 진행' 같은 모순 문구 방지
            if with_detail:
                phrase += ", " + rng.choice(DETAIL_PHRASES.get(st, DETAIL_PHRASES["진행"]))
            done_lines.append(f" - {project_ref(t.project_code, rng)} {task_label(t, rng)} : {phrase}")
            truth_items.append({"project": t.project_code, "task": t.task_id, "progress": cur,
                                "status": stated_status(st, cur, with_detail)})
            if cur >= 1.0:
                self.reported_done.add(t.task_id)
            else:
                plan_lines.append(f" - {project_ref(t.project_code, rng)} {task_label(t, rng)} 계속 진행")
        if not done_lines and emp in SUPPORT_LINES:
            done_lines.append(f" - {SUPPORT_LINES[emp]}")
        # 차주 시작 예정 태스크
        nxt_s, nxt_e = end + timedelta(days=3), end + timedelta(days=7)
        for t in self.tasks_of(emp):
            if nxt_s <= t.start <= nxt_e:
                plan_lines.append(f" - {project_ref(t.project_code, rng)} {t.name} 착수 예정")
        issues = S.PERSONAL_ISSUES.get((emp, week), [])

        period = f"{fmt_date(start)} ~ {end.month:02d}.{end.day:02d}"
        body = [
            "1. 금주 실적", *done_lines, "",
            "2. 차주 계획", *(plan_lines or [" - 특이사항 없음"]), "",
            "3. 이슈/요청사항", *([f" - {i}" for i in issues] or [" - 없음"]),
        ]
        if emp in S.MAIL_STYLE_REPORTERS:
            head = [f"From: {name} <{emp.lower()}@example.com>",
                    "To: 팀장 <team-lead@example.com>",
                    f"Date: {fmt_date(end, True)} 17:{rng.randint(10, 59)}",
                    f"Subject: [주간보고] {name} {period}", "",
                    "팀장님, 금주 주간보고 드립니다.", ""]
            tail = ["", "감사합니다.", f"{name} 드림"]
        else:
            head = [f"제목: [주간보고] {period} / {name}({TEAM[emp]})", ""]
            tail = []
        fname = f"주간보고_{name}_{end:%Y%m%d}.txt"
        self._write_txt(fname, head + body + tail)
        self._record(fname, "personal_weekly", name, None, start, end, truth_items, issues)

    # --- 개인 일일보고 --------------------------------------------------------
    def personal_daily(self, emp: str, day: date) -> None:
        rng, name = self.rng, self.names[emp]
        lines, truth_items = [], []
        for t in self.tasks_of(emp):
            if not self.reportable(t, day, day):              # 일일보고는 완료 표시를 갱신하지 않음(주간보고가 정리)
                continue
            cur = self.truth.actual(t.task_id, day)
            st = status_of(t, cur, day, None)
            if st == "미착수":
                continue
            prev = self.truth.actual(t.task_id, day - timedelta(days=1))
            lines.append(f" - {project_ref(t.project_code, rng)} {task_label(t, rng)}: "
                         f"{progress_phrase(cur, prev, rng)}")
            truth_items.append({"project": t.project_code, "task": t.task_id, "progress": cur,
                                "status": stated_status(st, cur, explicit_detail=False)})
        tomorrow = [f" - {l.split(':')[0].strip(' -')} 이어서 진행" for l in lines[:2]]
        content = [f"[일일보고] {fmt_date(day, True)} / {name}", "",
                   "■ 오늘 한 일", *lines, "",
                   "■ 내일 할 일", *tomorrow, "",
                   "■ 이슈", " - 없음"]
        fname = f"일일보고_{name}_{day:%Y%m%d}.txt"
        self._write_txt(fname, content)
        self._record(fname, "personal_daily", name, None, day, day, truth_items, [])

    # --- PM 주간보고 ----------------------------------------------------------
    def pm_weekly(self, code: str, fmt: str, week: str, start: date, end: date) -> None:
        proj = next(p for p in self.hr.projects if p.code == code)
        pm = self.names[proj.pm_id]
        rows, truth_items = [], []
        as_of = end - timedelta(days=2)       # PM은 수요일 취합 기준 → 같은 주 개인 보고와 값 차이(충돌 해소 데모)
        for t in (t for t in self.hr.tasks if t.project_code == code and t.start <= end):
            cur = self.truth.actual(t.task_id, as_of)
            st = status_of(t, cur, as_of, week)
            risk = "-"
            if st == "지연":
                risk = "일정 지연"
            elif st == "보류":
                risk = "외부 의존"
            rows.append([t.task_id, t.name, self.names[t.assignee_id], f"{pct(cur)}%", st, risk])
            truth_items.append({"project": code, "task": t.task_id, "progress": cur, "status": st})
        issues = S.PM_ISSUES.get(code, {}).get(week, [])
        summary = S.PM_SUMMARY[code]
        title = f"[PM 주간보고] {code} {proj.name}"
        meta = [f"보고기간: {fmt_date(start)} ~ {fmt_date(end)}", f"작성자: {pm} (PM)",
                f"프로젝트 기간: {fmt_date(proj.start)} ~ {fmt_date(proj.end)}"]
        header = ["태스크ID", "태스크명", "담당", "진척률", "상태", "리스크"]
        fname = f"PM주간보고_{code}_{end:%Y%m%d}.{fmt}"
        if fmt == "pdf" and self.font:
            self._write_pdf(fname, title, meta, header, rows, issues, summary)
        else:
            if fmt == "pdf":
                fname = fname.replace(".pdf", ".txt")
            table = [" | ".join(header)] + [" | ".join(r) for r in rows]
            self._write_txt(fname, [title, *meta, "", "■ 태스크 현황", *table, "",
                                    "■ 이슈 및 리스크", *([f" - {i}" for i in issues] or [" - 특이사항 없음"]), "",
                                    "■ 총평", summary])
        self._record(fname, "pm_weekly", pm, code, start, end, truth_items, issues)

    # --- 출력 헬퍼 ------------------------------------------------------------
    def _write_txt(self, fname: str, lines: list[str]) -> None:
        (self.out / fname).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _write_pdf(self, fname, title, meta, header, rows, issues, summary) -> None:
        from fpdf import FPDF
        from fpdf.fonts import FontFace

        pdf = FPDF(format="A4")
        pdf.add_font("KR", "", str(self.font))
        pdf.add_page()
        pdf.set_font("KR", size=15)
        pdf.cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("KR", size=10)
        for m in meta:
            pdf.cell(0, 6, m, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
        pdf.set_font("KR", size=12)
        pdf.cell(0, 8, "■ 태스크 현황", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("KR", size=9)
        heading = FontFace(emphasis="", fill_color=(221, 235, 247))
        with pdf.table(col_widths=(18, 62, 16, 14, 14, 18), text_align="CENTER",
                       headings_style=heading) as table:
            for r in [header] + rows:
                row = table.row()
                for v in r:
                    row.cell(v)
        pdf.ln(4)
        pdf.set_font("KR", size=12)
        pdf.cell(0, 8, "■ 이슈 및 리스크", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("KR", size=10)
        for i in issues or ["특이사항 없음"]:
            pdf.multi_cell(0, 6, f" - {i}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
        pdf.set_font("KR", size=12)
        pdf.cell(0, 8, "■ 총평", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("KR", size=10)
        pdf.multi_cell(0, 6, summary)
        pdf.output(str(self.out / fname))

    def _record(self, fname, rtype, author, project, start, end, items, issues) -> None:
        self.records.append({"file": fname, "report_type": rtype, "author": author, "project": project,
                             "period": {"start": start.isoformat(), "end": end.isoformat()},
                             "items": items, "issues": issues})


# ---------------------------------------------------------------------------
# 4. 실행
# ---------------------------------------------------------------------------
def find_font(arg: str | None) -> Path | None:
    if arg:
        return Path(arg)
    return next((p for p in FONT_CANDIDATES if p.exists()), None)


def weighted(hr: HRData, fn) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for t in hr.tasks:
        out[t.project_code] += t.weight * fn(t)
    return dict(out)


def _rel(path: Path) -> Path:
    return path.relative_to(ROOT) if path.is_relative_to(ROOT) else path


def main() -> None:
    ap = argparse.ArgumentParser(description="목업 HR 엑셀 + 보고서 생성")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--font", help="PDF용 한글 TTF 경로 (기본: 맑은 고딕/나눔고딕 자동 탐색)")
    ap.add_argument("--clean", action="store_true", help="기존 보고서 파일 삭제 후 생성")
    ap.add_argument("--out", type=Path, help="분석 폴더(data/raw) 대신 이 폴더의 hr/·reports/에 생성 "
                                             "(업로드 시연용 파일 준비)")
    args = ap.parse_args()

    cfg = load_config()
    rng = random.Random(args.seed)
    hr, truth = build_hr(rng)

    out = args.out.resolve() if args.out else None
    hr_dir = out / "hr" if out else cfg.paths.hr_excel
    hr_dir.mkdir(parents=True, exist_ok=True)
    excel_path = hr_dir / "HR_프로젝트_인력분포_2026H2.xlsx"
    write_excel(hr, excel_path)

    report_dir = out / "reports" if out else cfg.paths.reports
    report_dir.mkdir(parents=True, exist_ok=True)
    if args.clean and report_dir.exists():
        for f in report_dir.glob("*"):
            if f.suffix in {".txt", ".pdf"}:
                f.unlink()
    font = find_font(args.font)
    if font is None:
        print("[경고] 한글 폰트를 찾지 못해 PDF 대신 TXT로 생성합니다. --font로 지정하세요.")
    w = ReportWriter(hr, truth, report_dir, rng, font)

    for week, start, end in S.REPORT_WEEKS:                  # 시간 순서대로: 일일보고 → 주간보고
        for day in (x for x in S.DAILY_DATES if start <= x <= end):
            for emp in S.DAILY_REPORTERS:
                w.personal_daily(emp, day)
        for emp in S.PERSONAL_REPORTERS:
            if (emp, week) not in S.MISSING_REPORTS:
                w.personal_weekly(emp, week, start, end)
        for code, fmt in S.PM_REPORTS.items():
            w.pm_weekly(code, fmt, week, start, end)

    truth_dir = ROOT / "data" / "mock_truth"
    truth_dir.mkdir(parents=True, exist_ok=True)
    (truth_dir / "report_truth.json").write_text(
        json.dumps(w.records, ensure_ascii=False, indent=2), encoding="utf-8")
    base = cfg.base_date
    task_truth = {t.task_id: {"planned": round(planned_progress(t, base), 3),
                              "actual": truth.actual(t.task_id, base)} for t in hr.tasks}
    (truth_dir / "task_truth.json").write_text(
        json.dumps(task_truth, ensure_ascii=False, indent=2), encoding="utf-8")

    # --- 요약 출력 -------------------------------------------------------------
    n_pdf = sum(1 for r in w.records if r["file"].endswith(".pdf"))
    print(f"엑셀: {_rel(excel_path)}  (인력 {len(hr.employees)} / 프로젝트 {len(hr.projects)} / "
          f"태스크 {len(hr.tasks)} / 투입 {len(hr.allocations)}칸)")
    print(f"보고서: {len(w.records)}개 (PDF {n_pdf}) → {_rel(report_dir)}")
    plan = weighted(hr, lambda t: planned_progress(t, base))
    act = weighted(hr, lambda t: truth.actual(t.task_id, base))
    print(f"\n[정답 기준 진행도 @ {base}]  프로젝트 | 계획 | 실적 | 차이")
    for p in hr.projects:
        print(f"  {p.code} {p.name:<22} {plan[p.code]:6.1%} {act[p.code]:6.1%} {plan[p.code] - act[p.code]:+6.1%}")
    month = f"{base:%Y-%m}"
    load: dict[str, float] = defaultdict(float)
    for a in hr.allocations:
        if a.month == month:
            load[a.emp_id] += a.mm
    names = {e.emp_id: e.name for e in hr.employees}
    over = [f"{names[e]}({v})" for e, v in load.items() if v > cfg.saturation.high]
    under = [f"{names[e]}({v})" for e, v in load.items() if v < cfg.saturation.low]
    print(f"\n[{month} 포화도] 과부하: {', '.join(over) or '없음'} / 여유: {', '.join(under) or '없음'}")


if __name__ == "__main__":
    main()
