"""전체 파이프라인: ① 수집 → ② 파싱 → ③ 정규화 → ④ 지표 계산 → ⑤ 페르소나 인사이트 → 저장.

실행:
    .venv\\Scripts\\python -m core.pipeline [--mode rule_only|hybrid|llm_only] [--base-date 2026-12-04] [--no-insights]

산출물 (config.paths.processed):
    pipeline_result.json   대시보드가 읽는 전체 결과
    task_metrics.csv       태스크별 계획/실적/편차 (엑셀로 바로 열람, UTF-8 BOM)
    project_metrics.csv    프로젝트별 진행도
    saturation.csv         인원 × 월 M/M 합계와 등급
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import time
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from core.config import AppConfig, load_config
from core.ingest.excel_loader import find_latest_excel, load_hr
from core.ingest.report_loader import load_reports
from core.metrics.progress import (ProgressPoint, ProjectMetric, TaskMetric, progress_history,
                                   project_metrics, task_metrics)
from core.metrics.saturation import (CapacityByJob, MonthlyLoad, SaturationAlert, alerts, capacity_by_job,
                                     monthly_loads)
from core.models import HRData, ParsedReport, ReportType
from core.normalize import NormalizedResult, normalize
from core.parse.router import parse_reports
from core.persona.engine import PersonaInsight, generate_all

log = logging.getLogger(__name__)
RESULT_FILE = "pipeline_result.json"


class RunInfo(BaseModel):
    generated_at: datetime
    base_date: date
    elapsed_sec: float
    hr_file: str
    report_files: int
    llm_mode: str
    llm_roles: dict[str, str]           # role → "gemini/gemini-x (사용 가능|규칙기반)"
    parser_counts: dict[str, int]       # rule / llm:... 별 문서 수


class Kpi(BaseModel):
    projects_active: int
    projects_delayed: int
    projects_warn: int
    projects_done: int
    people_over: int
    people_under: int
    submission_rate: float | None       # 최근 주차 주간보고 제출률 (제출 대상 기준)
    submission_week: date | None
    avg_planned: float                  # 진행 중 프로젝트 평균
    avg_actual: float
    conflicts: int
    unmatched: int
    low_confidence_docs: int


class PipelineResult(BaseModel):
    run: RunInfo
    kpi: Kpi
    hr: HRData
    reports: list[ParsedReport]
    normalized: NormalizedResult
    tasks: list[TaskMetric]
    projects: list[ProjectMetric]
    history: list[ProgressPoint]
    loads: list[MonthlyLoad]
    alerts: list[SaturationAlert]
    capacity: list[CapacityByJob]
    insights: list[PersonaInsight] = Field(default_factory=list)   # ⑤ 페르소나별 인사이트·액션 플랜
    persona_errors: list[str] = Field(default_factory=list)       # 로드 실패한 페르소나 md


# ---------------------------------------------------------------------------
def run(cfg: AppConfig | None = None, base_date: date | None = None, save: bool = True,
        insights: bool = True) -> PipelineResult:
    t0 = time.perf_counter()
    cfg = cfg or load_config()
    base = base_date or cfg.base_date

    # ① 수집
    hr_path = find_latest_excel(cfg.paths.hr_excel) if cfg.paths.hr_excel.is_dir() else cfg.paths.hr_excel
    hr = load_hr(hr_path, base)
    raws = load_reports(cfg.paths.reports)

    # ② 파싱 → ③ 정규화
    reports = parse_reports(raws, hr, cfg)
    norm = normalize(reports, hr, base, cfg.progress.report_priority)

    # ④ 지표
    tms = task_metrics(hr, norm, base, cfg.progress)
    pms = project_metrics(hr, tms, base, cfg.progress)
    week_ends = [r.period.end for r in reports
                 if r.report_type != ReportType.PERSONAL_DAILY and r.period.end <= base]
    history = progress_history(reports, hr, week_ends + [base], cfg.progress.report_priority)
    loads = monthly_loads(hr, cfg.saturation)
    alerts_ = alerts(loads, base)
    capacity = capacity_by_job(loads)

    result = PipelineResult(
        run=_run_info(cfg, base, hr_path, raws, reports, time.perf_counter() - t0),
        kpi=_kpi(cfg, base, reports, norm, pms, loads),
        hr=hr, reports=reports, normalized=norm, tasks=tms, projects=pms, history=history,
        loads=loads, alerts=alerts_, capacity=capacity)

    # ⑤ 페르소나 인사이트 (판단 모델 또는 규칙 템플릿)
    if insights:
        result.insights, result.persona_errors = generate_all(result, cfg)
        result.run.elapsed_sec = round(time.perf_counter() - t0, 2)
    if save:
        save_result(result, cfg.paths.processed)
    return result


def _run_info(cfg, base, hr_path: Path, raws, reports, elapsed) -> RunInfo:
    roles = {}
    for role, spec in cfg.llm.models.items():
        state = "사용 가능" if cfg.llm.role_available(role) else "규칙기반"
        roles[role] = f"{spec.provider}/{spec.name} ({state})"
    counts: dict[str, int] = {}
    for r in reports:
        counts[r.parser] = counts.get(r.parser, 0) + 1
    return RunInfo(generated_at=datetime.now(), base_date=base, elapsed_sec=round(elapsed, 2),
                   hr_file=hr_path.name, report_files=len(raws), llm_mode=cfg.llm.mode if cfg.llm.enabled
                   else "rule_only", llm_roles=roles, parser_counts=counts)


def _kpi(cfg, base, reports, norm: NormalizedResult, pms: list[ProjectMetric], loads) -> Kpi:
    active = [p for p in pms if p.flag not in ("완료", "착수전")]
    month = f"{base:%Y-%m}"
    cur = [l for l in loads if l.month == month]
    weeks = sorted({s.week_end for s in norm.submissions})
    last = weeks[-1] if weeks else None
    subs = [s for s in norm.submissions if s.week_end == last and s.expected]
    return Kpi(
        projects_active=len(active),
        projects_delayed=sum(p.flag == "지연" for p in pms),
        projects_warn=sum(p.flag == "주의" for p in pms),
        projects_done=sum(p.flag == "완료" for p in pms),
        people_over=sum(l.level == "과부하" for l in cur),
        people_under=sum(l.level == "여유" for l in cur),
        submission_rate=round(sum(s.source_file is not None for s in subs) / len(subs), 3) if subs else None,
        submission_week=last,
        avg_planned=round(sum(p.planned for p in active) / len(active), 4) if active else 0.0,
        avg_actual=round(sum(p.actual for p in active) / len(active), 4) if active else 0.0,
        conflicts=sum(1 for t in norm.tasks.values() if t.conflicts),
        unmatched=len(norm.unmatched),
        low_confidence_docs=sum(r.confidence < cfg.llm.hybrid_confidence_threshold for r in reports))


# ---------------------------------------------------------------------------
def save_result(result: PipelineResult, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / RESULT_FILE).write_text(result.model_dump_json(indent=1), encoding="utf-8")
    _csv(out_dir / "task_metrics.csv", [m.model_dump(mode="json") for m in result.tasks])
    _csv(out_dir / "project_metrics.csv", [m.model_dump(mode="json") for m in result.projects])
    _csv(out_dir / "saturation.csv",
         [{**l.model_dump(mode="json", exclude={"by_project"}),
           "by_project": ", ".join(f"{k}:{v}" for k, v in l.by_project.items())} for l in result.loads])


def _csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def load_result(out_dir: Path | None = None) -> PipelineResult | None:
    """대시보드용: 저장된 결과 읽기 (없으면 None)."""
    out_dir = out_dir or load_config().paths.processed
    path = out_dir / RESULT_FILE
    if not path.exists():
        return None
    return PipelineResult.model_validate_json(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
def _print_summary(r: PipelineResult) -> None:
    k = r.kpi
    print(f"기준일 {r.run.base_date} | HR {r.run.hr_file} | 보고서 {r.run.report_files}개 | "
          f"모드 {r.run.llm_mode} | 파서 {r.run.parser_counts} | {r.run.elapsed_sec}s")
    for role, s in r.run.llm_roles.items():
        print(f"  LLM {role:<9}: {s}")
    print(f"\n[KPI] 진행 {k.projects_active} · 지연 {k.projects_delayed} · 주의 {k.projects_warn} · "
          f"완료 {k.projects_done} | 과부하 {k.people_over}명 · 여유 {k.people_under}명 | "
          f"보고 제출률 {k.submission_rate:.0%} ({k.submission_week}) | 충돌 {k.conflicts} · "
          f"매칭실패 {k.unmatched} · 저신뢰 문서 {k.low_confidence_docs}")
    print("\n[프로젝트]  코드 | 계획 | 실적 | 차이 | SPI | 일정편차 | 상태 | 지연태스크")
    for p in r.projects:
        slip = f"{p.slip_days:+d}일" if p.slip_days is not None else "-"
        spi = f"{p.spi:.2f}" if p.spi is not None else "-"
        print(f"  {p.code} {p.planned:6.1%} {p.actual:6.1%} {p.gap:+6.1%} {spi:>5} {slip:>6}  {p.flag:<3} "
              f"{p.n_delayed}/{p.n_tasks}")
    delayed = [t for t in r.tasks if t.flag in ("지연", "보류")]
    print(f"\n[지연·보류 태스크 {len(delayed)}건]")
    for t in sorted(delayed, key=lambda t: -t.gap):
        slip = f"{t.slip_days:+d}일" if t.slip_days is not None else "미착수"
        print(f"  {t.task_id} {t.name:<22} {t.assignee}  계획 {t.planned:.0%} / 실적 {t.actual:.0%}  "
              f"({slip}) {t.flag}")
    print("\n[포화도 알림 — 기준월~3개월]")
    for a in r.alerts:
        print(f"  {a.level:<3} {a.name}({a.job}) {', '.join(a.months)}  "
              f"{'최대' if a.level == '과부하' else '최소'} {a.peak_mm} M/M, 기준월부터 {a.consecutive}개월")
    for ins in r.insights:
        print(f"\n[페르소나 {ins.icon} {ins.persona_name}] {ins.mode}{' (캐시)' if ins.cached else ''}")
        for s in ins.summary:
            print(f"  · {s}")
        for a in ins.actions[:3]:
            print(f"  → {a.action} / {a.owner} / {a.due}")
        if ins.note:
            print(f"  ※ {ins.note}")
    for e in r.persona_errors:
        print(f"  ⚠ 페르소나 로드 실패: {e}")


def main() -> None:
    ap = argparse.ArgumentParser(description="도큐먼트 AI × 페르소나 파이프라인")
    ap.add_argument("--mode", choices=["rule_only", "hybrid", "llm_only"], help="config의 llm.mode 덮어쓰기")
    ap.add_argument("--base-date", type=date.fromisoformat, help="기준일 덮어쓰기 (YYYY-MM-DD)")
    ap.add_argument("--no-insights", action="store_true", help="페르소나 인사이트 생략 (판단 모델 호출 0)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    for noisy in ("httpx", "httpx2", "google_genai", "google_genai.models"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    cfg = load_config()
    if args.mode:
        cfg.llm.mode = args.mode
    result = run(cfg, args.base_date, insights=not args.no_insights)
    _print_summary(result)
    print(f"\n저장: {cfg.paths.processed / RESULT_FILE}")


if __name__ == "__main__":
    main()
