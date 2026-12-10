"""도메인 데이터 모델 (HR 엑셀 + 보고서 추출 결과 공통 스키마)."""
from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

MM_UNIT = 0.25  # M/M 최소 관리 단위


# ---------------------------------------------------------------------------
# HR 엑셀 (정형 데이터)
# ---------------------------------------------------------------------------
class Employee(BaseModel):
    emp_id: str                 # 사번 (E001)
    name: str                   # 이름
    job: str                    # 직무: AI에이전트 개발 / 백엔드 개발 / 프론트엔드 개발 / PM
    level: str                  # 직급: 선임 / 책임 / 수석
    team: str                   # 소속팀
    hire_date: date             # 입사일


class Project(BaseModel):
    code: str                   # P01
    name: str
    category: str               # 외부 고객 / 사내 / 사내 R&D
    start: date
    end: date
    pm_id: str
    status: str                 # 착수 / 진행 / 완료


class Task(BaseModel):
    task_id: str                # P01-T03
    project_code: str
    name: str
    assignee_id: str
    start: date
    end: date
    weight: float = Field(gt=0, le=1)
    baseline_progress: float = Field(0.0, ge=0, le=1)   # 엑셀의 '진척률(기준일)' 값
    baseline_date: date | None = None


class Allocation(BaseModel):
    """투입계획 한 칸: 사람 × 프로젝트 × 월 = M/M."""
    emp_id: str
    project_code: str
    month: str                  # 'YYYY-MM'
    mm: float

    @field_validator("mm")
    @classmethod
    def _quarter_step(cls, v: float) -> float:
        if v <= 0 or abs(v / MM_UNIT - round(v / MM_UNIT)) > 1e-9:
            raise ValueError(f"M/M은 {MM_UNIT} 단위의 양수여야 합니다: {v}")
        return v


class ReportTarget(BaseModel):
    """'보고대상' 시트 한 행: 이 기간에 주간보고를 내야 하는 사람(개인) 또는 프로젝트(PM)."""
    kind: Literal["personal_weekly", "pm_weekly"]
    emp_id: str | None = None           # 개인 주간보고: 작성자 / PM 주간보고: 담당 PM(선택)
    project_code: str | None = None     # PM 주간보고 대상 프로젝트
    start: date | None = None           # 비우면 처음부터
    end: date | None = None             # 비우면 계속 (휴직·퇴사·투입 종료 시 입력)
    note: str = ""

    def active(self, week_start: date, week_end: date) -> bool:
        return (self.start is None or self.start <= week_end) and (self.end is None or self.end >= week_start)


class HRData(BaseModel):
    employees: list[Employee]
    projects: list[Project]
    tasks: list[Task]
    allocations: list[Allocation]
    report_targets: list[ReportTarget] | None = None   # None = '보고대상' 시트 없음 → 투입 기준으로 대상 산정


# ---------------------------------------------------------------------------
# 보고서 추출 결과 (규칙/LLM 파서 공통 출력)
# ---------------------------------------------------------------------------
class ReportType(str, Enum):
    PERSONAL_WEEKLY = "personal_weekly"
    PERSONAL_DAILY = "personal_daily"
    PM_WEEKLY = "pm_weekly"


class TaskStatus(str, Enum):
    IN_PROGRESS = "진행"
    DONE = "완료"
    DELAYED = "지연"
    ON_HOLD = "보류"
    NOT_STARTED = "미착수"


class Period(BaseModel):
    start: date
    end: date

    @model_validator(mode="after")
    def _order(self) -> "Period":
        if self.end < self.start:
            raise ValueError("period.end가 period.start보다 빠릅니다")
        return self


class ReportItem(BaseModel):
    project: str | None = None          # 매칭된 프로젝트 코드 (P01), 실패 시 None
    task: str | None = None             # 매칭된 태스크 ID (P01-T05), 실패 시 None
    task_text: str = ""                 # 보고서 원문 상의 태스크 표현
    progress: float | None = Field(None, ge=0, le=1)
    status: TaskStatus | None = None
    next_plan: str | None = None
    issues: list[str] = Field(default_factory=list)
    confidence: float = Field(1.0, ge=0, le=1)


class ParsedReport(BaseModel):
    source_file: str
    report_type: ReportType
    author: str | None = None
    project: str | None = None          # PM 보고서의 대상 프로젝트
    period: Period
    items: list[ReportItem] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    requests: list[str] = Field(default_factory=list)
    summary: str | None = None          # PM 보고 총평 등
    parser: str = "rule"                # rule | llm:<provider>/<model>
    confidence: float = Field(1.0, ge=0, le=1)
