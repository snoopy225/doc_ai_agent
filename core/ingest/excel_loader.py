"""HR 엑셀(인력 / 프로젝트 / WBS / 투입계획) → HRData.

- 시트·컬럼은 한글 헤더 기준으로 찾되, 약간의 표기 차이(공백, 동의어)는 허용
- WBS 담당자·프로젝트 PM은 '이름'으로 적혀 있으므로 사번으로 변환
- 투입계획은 'YYYY-MM' 형태의 월 컬럼을 세로로 펼쳐 Allocation 목록으로 변환
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from core.models import Allocation, Employee, HRData, Project, Task

log = logging.getLogger(__name__)

SHEETS = {"employees": "인력", "projects": "프로젝트", "wbs": "WBS", "allocation": "투입계획"}

# 내부 필드명 → 허용하는 헤더 표기
COLUMNS = {
    "employees": {"emp_id": ["사번"], "name": ["이름", "성명"], "job": ["직무"], "level": ["직급"],
                  "team": ["소속팀", "소속", "팀"], "hire_date": ["입사일"]},
    "projects": {"code": ["코드", "프로젝트코드"], "name": ["프로젝트명"], "category": ["구분", "고객/구분"],
                 "start": ["시작일"], "end": ["종료일"], "pm": ["PM", "담당PM"], "status": ["상태"]},
    "wbs": {"project_code": ["프로젝트코드", "프로젝트"], "task_id": ["태스크ID", "태스크 ID"],
            "name": ["태스크명"], "assignee": ["담당자", "담당"], "start": ["시작일"], "end": ["종료일"],
            "weight": ["가중치"]},
    "allocation": {"emp_id": ["사번"], "name": ["이름"], "project_code": ["프로젝트코드", "프로젝트"]},
}
MONTH_RE = re.compile(r"^(\d{4})[-./](\d{1,2})$")
BASELINE_RE = re.compile(r"진척률.*?(\d{1,2})\s*[/.월]\s*(\d{1,2})")


class ExcelFormatError(ValueError):
    pass


def find_latest_excel(folder: Path) -> Path:
    files = [p for p in folder.glob("*.xlsx") if not p.name.startswith("~$")]
    if not files:
        raise FileNotFoundError(f"HR 엑셀 파일이 없습니다: {folder}")
    return max(files, key=lambda p: p.stat().st_mtime)


def _norm(s: object) -> str:
    return re.sub(r"\s+", "", str(s))


def _rename(df: pd.DataFrame, sheet_key: str) -> pd.DataFrame:
    lookup = {_norm(alias): field for field, aliases in COLUMNS[sheet_key].items() for alias in aliases}
    df = df.rename(columns={c: lookup[_norm(c)] for c in df.columns if _norm(c) in lookup})
    missing = [f for f in COLUMNS[sheet_key] if f not in df.columns]
    if missing:
        raise ExcelFormatError(f"'{SHEETS[sheet_key]}' 시트에 필수 컬럼이 없습니다: {missing}")
    return df


def _to_date(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return pd.to_datetime(str(v)).date()


def _month_key(col) -> str | None:
    if isinstance(col, (datetime, date)):
        return f"{col.year}-{col.month:02d}"
    m = MONTH_RE.match(str(col).strip())
    return f"{m.group(1)}-{int(m.group(2)):02d}" if m else None


def _baseline_date(col: str, ref: date) -> date | None:
    """'진척률(10/31 기준)' → date. 연도는 기준일(ref) 이전의 가장 가까운 해로 추정."""
    m = BASELINE_RE.search(col)
    if not m:
        return None
    mo, dd = int(m.group(1)), int(m.group(2))
    year = ref.year if (mo, dd) <= (ref.month, ref.day) else ref.year - 1
    return date(year, mo, dd)


def load_hr(path: Path | str, ref_date: date | None = None) -> HRData:
    """엑셀 파일(또는 폴더 → 가장 최근 파일)을 읽어 HRData로 변환."""
    path = Path(path)
    if path.is_dir():
        path = find_latest_excel(path)
    ref_date = ref_date or date.today()
    book = pd.read_excel(path, sheet_name=None)
    for key, name in SHEETS.items():
        if name not in book:
            raise ExcelFormatError(f"'{name}' 시트가 없습니다 ({path.name})")

    # 인력
    emp_df = _rename(book[SHEETS["employees"]], "employees").dropna(subset=["emp_id"])
    employees = [Employee(emp_id=str(r.emp_id).strip(), name=str(r.name).strip(), job=str(r.job),
                          level=str(r.level), team=str(r.team), hire_date=_to_date(r.hire_date))
                 for r in emp_df.itertuples()]
    name_to_id = {e.name: e.emp_id for e in employees}

    def emp_id_of(v) -> str:
        v = str(v).strip()
        if v in name_to_id.values():
            return v
        if v not in name_to_id:
            raise ExcelFormatError(f"인력 시트에 없는 이름/사번입니다: {v}")
        return name_to_id[v]

    # 프로젝트
    prj_df = _rename(book[SHEETS["projects"]], "projects").dropna(subset=["code"])
    projects = [Project(code=str(r.code).strip(), name=str(r.name).strip(), category=str(r.category),
                        start=_to_date(r.start), end=_to_date(r.end), pm_id=emp_id_of(r.pm),
                        status=str(r.status))
                for r in prj_df.itertuples()]

    # WBS (+ 기준 진척률 컬럼은 선택)
    wbs_raw = book[SHEETS["wbs"]]
    base_col = next((c for c in wbs_raw.columns if str(c).startswith("진척률")), None)
    base_date = _baseline_date(str(base_col), ref_date) if base_col else None
    wbs_df = _rename(wbs_raw, "wbs").dropna(subset=["task_id"])
    tasks = []
    for r in wbs_df.to_dict("records"):
        base = r.get(base_col) if base_col else None
        tasks.append(Task(task_id=str(r["task_id"]).strip(), project_code=str(r["project_code"]).strip(),
                          name=str(r["name"]).strip(), assignee_id=emp_id_of(r["assignee"]),
                          start=_to_date(r["start"]), end=_to_date(r["end"]), weight=float(r["weight"]),
                          baseline_progress=float(base) if pd.notna(base) else 0.0,
                          baseline_date=base_date))

    # 투입계획 (월 컬럼 melt)
    alloc_df = _rename(book[SHEETS["allocation"]], "allocation").dropna(subset=["emp_id"])
    month_cols = {c: _month_key(c) for c in alloc_df.columns if _month_key(c)}
    allocations = []
    for r in alloc_df.to_dict("records"):
        for col, month in month_cols.items():
            v = r[col]
            if pd.notna(v) and float(v) > 0:
                allocations.append(Allocation(emp_id=str(r["emp_id"]).strip(),
                                              project_code=str(r["project_code"]).strip(),
                                              month=month, mm=float(v)))

    _warn_inconsistencies(projects, tasks)
    log.info("HR 엑셀 로드: %s (인력 %d, 프로젝트 %d, 태스크 %d, 투입 %d칸)",
             path.name, len(employees), len(projects), len(tasks), len(allocations))
    return HRData(employees=employees, projects=projects, tasks=tasks, allocations=allocations)


def _warn_inconsistencies(projects: list[Project], tasks: list[Task]) -> None:
    codes = {p.code for p in projects}
    weight: dict[str, float] = {}
    for t in tasks:
        if t.project_code not in codes:
            log.warning("WBS의 프로젝트코드 %s가 프로젝트 시트에 없습니다 (%s)", t.project_code, t.task_id)
        weight[t.project_code] = weight.get(t.project_code, 0) + t.weight
    for code, w in weight.items():
        if abs(w - 1.0) > 0.01:
            log.warning("%s 태스크 가중치 합계가 1.0이 아닙니다: %.2f (진행도 계산 시 정규화)", code, w)
