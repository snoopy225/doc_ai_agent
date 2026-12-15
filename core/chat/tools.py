"""챗봇 조회 기능 — 파이프라인 결과(PipelineResult)에서 질문에 필요한 수치·표·차트만 뽑는다.

각 기능은 ToolResult를 돌려준다.
- data   : LLM이 답변을 쓸 때 근거로 받는 요약 JSON (숫자는 여기서만 나옴)
- text   : LLM 없이 보여 줄 템플릿 답변 (규칙 모드·LLM 실패 시)
- charts : 화면에 그릴 차트 지정 (그리기는 dashboard 쪽 담당 — core는 plotly에 의존하지 않음)
- tables : 화면에 함께 보여 줄 표
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from core.models import ReportType

if TYPE_CHECKING:
    from core.persona.loader import Persona
    from core.pipeline import PipelineResult

TYPE_LABEL = {ReportType.PERSONAL_WEEKLY: "개인 주간보고", ReportType.PERSONAL_DAILY: "개인 일일보고",
              ReportType.PM_WEEKLY: "PM 주간보고"}
FLAG_ICON = {"완료": "✓", "정상": "●", "주의": "▲", "지연": "▼", "보류": "‖", "예정": "○", "착수전": "○"}


@dataclass
class Chart:
    kind: str                       # project_gantt | progress_trend | people_gantt | saturation_heatmap | progress_bullet
    params: dict = field(default_factory=dict)


@dataclass
class Table:
    title: str
    rows: list[dict]


@dataclass
class ToolResult:
    tool: str
    title: str
    data: dict
    text: str
    charts: list[Chart] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    clarify: str | None = None      # 대상이 없어 되물어야 할 때


@dataclass
class Args:
    projects: list[str] = field(default_factory=list)
    person: str | None = None
    month: str | None = None
    persona: str | None = None
    level: str | None = None        # 과부하 | 여유


@dataclass
class Ctx:
    result: "PipelineResult"
    personas: list["Persona"]
    reports_dir: Path

    @property
    def base(self) -> date:
        return self.result.run.base_date

    @property
    def base_month(self) -> str:
        return f"{self.base:%Y-%m}"

    def pname(self, code: str) -> str:
        return next((p.name for p in self.result.hr.projects if p.code == code), code)

    def window(self, back: int = 1, ahead: int = 3) -> list[str]:
        months = sorted({l.month for l in self.result.loads})
        if self.base_month not in months:
            return months[:back + ahead + 1]
        i = months.index(self.base_month)
        return months[max(0, i - back): i + ahead + 1]


def pct(x: float | None) -> str:
    return "-" if x is None else f"{x:.0%}"


def slip(days: int | None) -> str:
    if days is None:
        return "-"
    return f"약 {days}일 지연" if days > 0 else ("일정대로" if days == 0 else f"약 {-days}일 앞섬")


def _project_list(ctx: Ctx) -> str:
    return ", ".join(f"{p.code} {p.name}" for p in ctx.result.hr.projects)


def _need_project(tool: str, title: str, ctx: Ctx) -> ToolResult:
    return ToolResult(tool, title, {}, "", clarify=f"어느 프로젝트를 말씀하시는지 알려 주세요. ({_project_list(ctx)})")


# ---------------------------------------------------------------------------
def overview(ctx: Ctx, a: Args) -> ToolResult:
    r, k = ctx.result, ctx.result.kpi
    projects = [{"code": p.code, "name": p.name, "category": p.category, "PM": p.pm, "status": p.flag,
                 "planned": pct(p.planned), "actual": pct(p.actual), "schedule": slip(p.slip_days),
                 "delayed_tasks": f"{p.n_delayed}/{p.n_tasks}"} for p in r.projects]
    over = [l.name for l in r.loads if l.month == ctx.base_month and l.level == "과부하"]
    under = [l.name for l in r.loads if l.month == ctx.base_month and l.level == "여유"]
    data = {"base_date": str(ctx.base), "projects_active": k.projects_active, "projects_delayed": k.projects_delayed,
            "projects_done": k.projects_done, "avg_planned": pct(k.avg_planned), "avg_actual": pct(k.avg_actual),
            f"overloaded_{ctx.base_month}": over, f"underloaded_{ctx.base_month}": under,
            "weekly_report_submission_rate": pct(k.submission_rate), "projects": projects}
    lines = [f"**기준일 {ctx.base} 전체 현황**",
             f"- 진행 중 프로젝트 {k.projects_active}개 (지연 {k.projects_delayed} · 주의 {k.projects_warn} · "
             f"완료 {k.projects_done})",
             f"- 평균 실적 {pct(k.avg_actual)} / 계획 {pct(k.avg_planned)}",
             f"- {ctx.base.month}월 과부하 {len(over)}명({', '.join(over) or '없음'}) · 여유 {len(under)}명",
             f"- 최근 주 주간보고 제출률 {pct(k.submission_rate)}"]
    lines += [f"- {FLAG_ICON[p.flag]} {p.code} {p.name}: {p.flag}, 실적 {pct(p.actual)} / 계획 {pct(p.planned)}"
              for p in r.projects if p.flag in ("지연", "주의")]
    return ToolResult("overview", "전체 현황", data, "\n".join(lines), charts=[Chart("progress_bullet")])


def project_summary(ctx: Ctx, a: Args) -> ToolResult:
    if not a.projects:
        return _need_project("project_summary", "프로젝트 현황", ctx)
    code = a.projects[0]
    r = ctx.result
    p = next(x for x in r.projects if x.code == code)
    tasks = [t for t in r.tasks if t.project_code == code]
    risky = sorted((t for t in tasks if t.flag in ("지연", "보류", "주의")), key=lambda t: -t.gap)
    issues = [i for i in r.normalized.issues if i.project == code or code in i.text or p.name[:6] in i.text]
    issues = sorted(issues, key=lambda i: i.as_of, reverse=True)[:6]
    staff = sorted({(al.emp_id, al.mm) for al in r.hr.allocations if al.project_code == code
                    and al.month == ctx.base_month})
    names = {e.emp_id: e.name for e in r.hr.employees}
    data = {"project": f"{code} {p.name}", "category": p.category, "PM": p.pm, "period": f"{p.start}~{p.end}",
            "time_elapsed": pct(p.time_elapsed), "planned": pct(p.planned), "actual": pct(p.actual),
            "gap_pp": round(p.gap * 100, 1), "SPI": p.spi, "schedule": slip(p.slip_days), "status": p.flag,
            "tasks_total": p.n_tasks, "tasks_done": p.n_done,
            "risky_tasks": [{"task": f"{t.task_id} {t.name}", "assignee": t.assignee, "planned": pct(t.planned),
                             "actual": pct(t.actual), "flag": t.flag, "schedule": slip(t.slip_days)} for t in risky],
            "recent_issues": [f"{i.as_of} {i.author or ''}: {i.text}" for i in issues],
            f"staff_{ctx.base_month}": [f"{names[e]} {mm} M/M" for e, mm in staff]}
    lines = [f"**{code} {p.name}** ({p.category} · PM {p.pm} · {p.start}~{p.end})",
             f"- 상태 **{FLAG_ICON[p.flag]} {p.flag}** — 실적 {pct(p.actual)} / 계획 {pct(p.planned)} "
             f"(차이 {p.gap * 100:+.1f}%p, {slip(p.slip_days)})",
             f"- 태스크 {p.n_tasks}개 중 완료 {p.n_done} · 지연·보류 {p.n_delayed} · 주의 {p.n_warn}"]
    for t in risky[:4]:
        lines.append(f"  - {FLAG_ICON[t.flag]} `{t.task_id}` {t.name} ({t.assignee}) 실적 {pct(t.actual)} / "
                     f"계획 {pct(t.planned)}")
    if issues:
        lines.append("- 최근 이슈: " + " / ".join(i.text for i in issues[:3]))
    if staff:
        lines.append(f"- {ctx.base.month}월 투입: " + ", ".join(f"{names[e]} {mm}" for e, mm in staff))
    return ToolResult("project_summary", f"{code} 현황", data, "\n".join(lines),
                      charts=[Chart("progress_trend", {"project": code})])


def project_gantt(ctx: Ctx, a: Args) -> ToolResult:
    codes = a.projects or [p.code for p in ctx.result.projects]
    ps = [p for p in ctx.result.projects if p.code in codes]
    data = {"projects": [{"project": f"{p.code} {p.name}", "period": f"{p.start}~{p.end}", "actual": pct(p.actual),
                          "planned": pct(p.planned), "status": p.flag} for p in ps],
            "note": "간트 차트를 화면에 표시함 (막대 채움 = 실적, 세로선 = 기준일, 빨간 태스크 = 지연)"}
    label = ", ".join(codes) if a.projects else "전체 프로젝트"
    text = (f"**{label} 간트 차트**입니다. 막대 채움은 실적 진행도, 세로선은 기준일({ctx.base})이며 "
            "지연 태스크는 빨간색으로 표시됩니다.")
    return ToolResult("project_gantt", f"{label} 간트", data, text,
                      charts=[Chart("project_gantt", {"projects": codes, "show_tasks": len(codes) <= 3})])


def project_staffing(ctx: Ctx, a: Args) -> ToolResult:
    if not a.projects:
        return _need_project("project_staffing", "인력 배정", ctx)
    code = a.projects[0]
    r = ctx.result
    p = next(x for x in r.hr.projects if x.code == code)
    months = [m for m in ctx.window(1, 4) if f"{p.start:%Y-%m}" <= m <= f"{p.end:%Y-%m}"] or ctx.window(1, 4)
    cap_months = ctx.window(0, 3)                  # 여유 판단은 프로젝트 종료 후 달도 포함
    names = {e.emp_id: e for e in r.hr.employees}
    by_emp: dict[str, dict[str, float]] = defaultdict(dict)
    for al in r.hr.allocations:
        if al.project_code == code:
            by_emp[al.emp_id][al.month] = al.mm
    loads = {(l.emp_id, l.month): l for l in r.loads}
    tasks_by = defaultdict(list)
    for t in r.tasks:
        if t.project_code == code:
            tasks_by[t.assignee_id].append(t)
    rows, data_rows = [], []
    for emp_id in sorted(by_emp, key=lambda e: -sum(by_emp[e].values())):
        e = names[emp_id]
        cur = loads.get((emp_id, ctx.base_month))
        open_tasks = [t for t in tasks_by[emp_id] if t.flag != "완료"]
        row = {"이름": e.name, "직무": e.job, **{m: f"{by_emp[emp_id][m]:g}" if m in by_emp[emp_id] else ""
                                                for m in months},
               f"{ctx.base.month}월 전체 합계": f"{cur.total_mm:g}" if cur else "0",
               "포화도": cur.level if cur else "-",
               "담당 태스크": ", ".join(f"{t.task_id}({t.flag})" for t in open_tasks) or "-"}
        rows.append(row)
        data_rows.append({"name": e.name, "job": e.job,
                          "mm_by_month": {m: by_emp[emp_id].get(m, 0) for m in months},
                          "project_total_mm": sum(by_emp[emp_id].values()),
                          "all_projects_total_by_month": {m: loads[(emp_id, m)].total_mm if (emp_id, m) in loads
                                                          else 0 for m in cap_months},
                          "free_mm_by_month": {m: max(0.0, 1.0 - (loads[(emp_id, m)].total_mm
                                                                   if (emp_id, m) in loads else 0)) for m in cap_months},
                          f"saturation_{ctx.base_month}": cur.level if cur else None,
                          "open_tasks": [f"{t.task_id} {t.name} ({t.flag}, 실적 {pct(t.actual)})" for t in open_tasks]})
    total_now = sum(v.get(ctx.base_month, 0) for v in by_emp.values())
    data = {"project": f"{code} {p.name}", "PM": next(x.pm for x in r.projects if x.code == code),
            "headcount": len(by_emp), f"project_mm_{ctx.base_month}": total_now,
            "members_with_free_capacity_by_month": {      # 전체 프로젝트 합계 기준 남는 M/M (1.0 − 합계)
                m: [f"{d['name']}({d['job']}) {d['free_mm_by_month'][m]:g} M/M" for d in data_rows
                    if d["free_mm_by_month"][m] >= 0.25] for m in cap_months},
            "members": data_rows}
    over = [d["name"] for d in data_rows if d[f"saturation_{ctx.base_month}"] == "과부하"]
    text = (f"**{code} {p.name}** 투입 인원은 {len(by_emp)}명이며, {ctx.base.month}월 투입 합계는 "
            f"{total_now:g} M/M입니다." + (f" 이 중 {', '.join(over)} 님은 다른 프로젝트 투입과 합쳐 과부하입니다." if over else ""))
    return ToolResult("project_staffing", f"{code} 인력 배정", data, text,
                      charts=[Chart("people_gantt", {"emp_ids": list(by_emp), "projects": None})],
                      tables=[Table(f"{code} 월별 투입 M/M", rows)])


def person_status(ctx: Ctx, a: Args) -> ToolResult:
    r = ctx.result
    e = next((x for x in r.hr.employees if x.name == a.person), None)
    if e is None:
        names = ", ".join(x.name for x in r.hr.employees)
        return ToolResult("person_status", "인력 현황", {}, "", clarify=f"누구를 말씀하시는지 이름을 알려 주세요. ({names})")
    month = a.month or ctx.base_month
    months = ctx.window(1, 3)
    if month not in months:
        months = sorted(set(months) | {month})
    loads = {l.month: l for l in r.loads if l.emp_id == e.emp_id}
    tasks = [t for t in r.tasks if t.assignee_id == e.emp_id]
    open_tasks = [t for t in tasks if t.flag != "완료"]
    subs = [s for s in r.normalized.submissions if s.who == e.name and s.expected]
    missing = [f"{s.week_start:%m/%d}~{s.week_end:%m/%d}" for s in subs if s.source_file is None]
    issues = sorted((i for i in r.normalized.issues if i.author == e.name), key=lambda i: i.as_of, reverse=True)[:4]
    alert = next((x for x in r.alerts if x.emp_id == e.emp_id), None)
    cur = loads.get(month)
    data = {"name": e.name, "job": e.job, "level": e.level, "team": e.team,
            "monthly_load": {m: {"total_mm": loads[m].total_mm, "level": loads[m].level,
                                 "by_project": loads[m].by_project} if m in loads else {"total_mm": 0}
                             for m in months},
            "alert": {"level": alert.level, "months": alert.months} if alert else None,
            "open_tasks": [{"task": f"{t.task_id} {t.name}", "period": f"{t.start}~{t.end}", "actual": pct(t.actual),
                            "planned": pct(t.planned), "flag": t.flag, "schedule": slip(t.slip_days)}
                           for t in open_tasks],
            "weekly_reports": {"submitted": sum(s.source_file is not None for s in subs), "missing_weeks": missing}
            if subs else "주간보고 대상 아님(제출 이력 없음)",
            "recent_issues": [f"{i.as_of}: {i.text}" for i in issues]}
    if cur:
        by = ", ".join(f"{c} {v:g}" for c, v in cur.by_project.items())
        head = f"{month[5:].lstrip('0')}월 투입 **{cur.total_mm:g} M/M ({cur.level})** — {by}"
    else:
        head = f"{month[5:].lstrip('0')}월 투입 없음"
    lines = [f"**{e.name}** ({e.team} · {e.job} · {e.level})", f"- {head}"]
    if alert:
        lines.append(f"- 기준월~3개월 {alert.level} 예상: {', '.join(alert.months)}")
    for t in open_tasks[:5]:
        lines.append(f"- {FLAG_ICON[t.flag]} `{t.task_id}` {t.name} 실적 {pct(t.actual)} / 계획 {pct(t.planned)} "
                     f"({t.flag})")
    if missing:
        lines.append(f"- 주간보고 미제출: {', '.join(missing)}")
    if issues:
        lines.append(f"- 최근 보고 이슈: {issues[0].text}")
    return ToolResult("person_status", f"{e.name} 현황", data, "\n".join(lines),
                      charts=[Chart("people_gantt", {"emp_ids": [e.emp_id], "projects": None})])


def saturation(ctx: Ctx, a: Args) -> ToolResult:
    r = ctx.result
    month = a.month or ctx.base_month
    cur = sorted((l for l in r.loads if l.month == month), key=lambda l: -l.total_mm)
    over = [l for l in cur if l.level == "과부하"]
    under = [l for l in cur if l.level == "여유"]
    idle = {e.emp_id for e in r.hr.employees} - {l.emp_id for l in cur}
    names = {e.emp_id: e for e in r.hr.employees}
    cap = [c for c in r.capacity if c.month == month]
    fmt = lambda l: {"name": l.name, "job": l.job, "total_mm": l.total_mm, "by_project": l.by_project}  # noqa: E731
    data = {"month": month, "thresholds": "<0.75 여유 / 0.75~1.0 적정 / >1.0 과부하",
            "overloaded": [fmt(l) for l in over], "underloaded": [fmt(l) for l in under],
            "not_allocated": [names[i].name for i in idle],
            "capacity_by_job": [{"job": c.job, "headcount": c.headcount, "available_mm": c.available_mm,
                                 "over_mm": c.over_mm} for c in cap],
            "forecast_alerts": [{"name": x.name, "level": x.level, "months": x.months} for x in r.alerts]}
    if a.level == "과부하":
        data.pop("underloaded")
    elif a.level == "여유":
        data.pop("overloaded")
    m = f"{month[5:].lstrip('0')}월"
    lines = [f"**{month} 인력 포화도** (여유 < 0.75 ≤ 적정 ≤ 1.0 < 과부하)"]
    if a.level != "여유":
        lines.append(f"- 🔴 과부하 {len(over)}명: " + (", ".join(
            f"{l.name}({l.job}) {l.total_mm:g} M/M [{', '.join(f'{c} {v:g}' for c, v in l.by_project.items())}]"
            for l in over) or "없음"))
    if a.level != "과부하":
        lines.append(f"- 🔵 여유 {len(under)}명: " + (", ".join(f"{l.name}({l.job}) {l.total_mm:g}" for l in under)
                                                     or "없음"))
        if idle:
            lines.append(f"- 미투입 {len(idle)}명: " + ", ".join(names[i].name for i in idle))
    if cap:
        lines.append(f"- {m} 직무별 가용 M/M: " + ", ".join(f"{c.job} {c.available_mm:g}" for c in cap))
    emp_ids = [l.emp_id for l in over + under] or None
    return ToolResult("saturation", f"{month} 포화도", data, "\n".join(lines),
                      charts=[Chart("saturation_heatmap", {"emp_ids": emp_ids, "months": ctx.window(1, 4)})])


def delays(ctx: Ctx, a: Args) -> ToolResult:
    r = ctx.result
    tasks = [t for t in r.tasks if t.flag in ("지연", "보류") and (not a.projects or t.project_code in a.projects)]
    tasks.sort(key=lambda t: -t.gap)
    projects = [p for p in r.projects if p.flag in ("지연", "주의") and (not a.projects or p.code in a.projects)]
    data = {"delayed_projects": [{"project": f"{p.code} {p.name}", "status": p.flag, "planned": pct(p.planned),
                                  "actual": pct(p.actual), "schedule": slip(p.slip_days)} for p in projects],
            "delayed_tasks": [{"task": f"{t.task_id} {t.name}", "assignee": t.assignee, "planned": pct(t.planned),
                               "actual": pct(t.actual), "flag": t.flag, "schedule": slip(t.slip_days),
                               "end": str(t.end)} for t in tasks]}
    lines = ["**지연 현황**"]
    lines += [f"- {FLAG_ICON[p.flag]} 프로젝트 {p.code} {p.name}: {p.flag} ({slip(p.slip_days)}, 실적 {pct(p.actual)} / "
              f"계획 {pct(p.planned)})" for p in projects] or ["- 지연·주의 프로젝트 없음"]
    lines += [f"- {FLAG_ICON[t.flag]} `{t.task_id}` {t.name} — {t.assignee}, 실적 {pct(t.actual)} / 계획 {pct(t.planned)} "
              f"({slip(t.slip_days) if t.slip_days is not None else '미착수'})" for t in tasks]
    codes = sorted({t.project_code for t in tasks}) or a.projects
    return ToolResult("delays", "지연 현황", data, "\n".join(lines),
                      charts=[Chart("project_gantt", {"projects": codes, "show_tasks": True})] if codes else [])


def report_status(ctx: Ctx, a: Args) -> ToolResult:
    r = ctx.result
    subs = r.normalized.submissions
    weeks = sorted({(s.week_start, s.week_end) for s in subs})
    missing = [s for s in subs if s.source_file is None]
    low = [x for x in r.reports if x.confidence < 0.7]
    llm = [x.source_file for x in r.reports if x.parser.startswith("llm")]
    rows = []
    for s in subs:
        rows.append((s.who, f"{s.week_start:%m/%d}~{s.week_end:%m/%d}",
                     "❌" if s.source_file is None else ("✅" if s.expected else "✅ 대상 외")))
    table = defaultdict(dict)
    for who, wk, mark in rows:
        table[who][wk] = mark
    data = {"weeks": [f"{a_:%m/%d}~{b:%m/%d}" for a_, b in weeks],
            "latest_week_submission_rate": pct(r.kpi.submission_rate),
            "target_source": "HR 엑셀 보고대상 시트" if r.hr.report_targets is not None else "투입 기준",
            "missing": [f"{s.who} ({s.week_start:%m/%d}~{s.week_end:%m/%d} 주)" for s in missing],
            "never_submitted": sorted({s.who for s in subs if s.expected}
                                      - {s.who for s in subs if s.expected and s.source_file}),
            "documents": len(r.reports), "llm_parsed_documents": llm, "low_confidence_documents":
                [x.source_file for x in low],
            "daily_reports": sum(x.report_type == ReportType.PERSONAL_DAILY for x in r.reports)}
    lines = [f"**주간보고 제출 현황** ({len(weeks)}주, 최근 주 제출률 {pct(r.kpi.submission_rate)})",
             "- 미제출: " + (", ".join(data["missing"]) or "없음"),
             *([f"- 한 번도 제출하지 않은 대상: {', '.join(data['never_submitted'])}"] if data["never_submitted"] else []),
             f"- 분석한 보고서 {len(r.reports)}개 (LLM 재처리 {len(llm)}개, 추출 품질 낮음(원문 확인 권장) {len(low)}개)"]
    return ToolResult("report_status", "보고 제출 현황", data, "\n".join(lines),
                      tables=[Table("작성자·프로젝트 × 주차", [{"작성자·프로젝트": k, **v} for k, v in table.items()])])


def issues(ctx: Ctx, a: Args) -> ToolResult:
    r = ctx.result
    items = r.normalized.issues
    if a.projects:
        names = {c: ctx.pname(c) for c in a.projects}
        items = [i for i in items if i.project in a.projects or any(c in i.text or n[:6] in i.text
                                                                    for c, n in names.items())]
    if a.person:
        items = [i for i in items if i.author == a.person]
    items = sorted(items, key=lambda i: i.as_of, reverse=True)
    requests = [(x.source_file, x.author, q) for x in r.reports for q in x.requests
                if (not a.person or x.author == a.person) and (not a.projects or x.project in a.projects)]
    data = {"filter": {"projects": a.projects, "person": a.person},
            "issues": [{"date": str(i.as_of), "author": i.author, "project": i.project, "text": i.text}
                       for i in items[:15]],
            "requests": [f"{au}: {q}" for _, au, q in requests[:10]]}
    target = ", ".join(a.projects) or a.person or "전체"
    lines = [f"**{target} 보고서 이슈** ({len(items)}건, 최신순)"]
    lines += [f"- {i.as_of:%m/%d} {i.author or ''}{' [' + i.project + ']' if i.project else ''}: {i.text}"
              for i in items[:8]] or ["- 없음"]
    if requests:
        lines.append("- 요청사항: " + " / ".join(q for _, _, q in requests[:3]))
    return ToolResult("issues", f"{target} 이슈", data, "\n".join(lines))


def report_summary(ctx: Ctx, a: Args) -> ToolResult:
    r = ctx.result
    docs = [x for x in r.reports if (a.person and x.author == a.person)
            or (a.projects and x.project in a.projects and x.report_type == ReportType.PM_WEEKLY)]
    if not docs:
        return ToolResult("report_summary", "보고서 요약", {}, "",
                          clarify="어떤 보고서인지 작성자 이름이나 프로젝트(PM 주간보고)를 알려 주세요.")
    weekly = [x for x in docs if x.report_type != ReportType.PERSONAL_DAILY] or docs
    doc = max(weekly, key=lambda x: (x.period.end, x.source_file))
    path = ctx.reports_dir / doc.source_file
    raw = ""
    if path.exists():
        from core.ingest.report_loader import load_report
        raw = load_report(path).text[:3000]
    data = {"file": doc.source_file, "type": TYPE_LABEL[doc.report_type], "author": doc.author,
            "project": doc.project, "period": f"{doc.period.start}~{doc.period.end}",
            "extracted_items": [{"task": it.task, "text": it.task_text, "progress": pct(it.progress),
                                 "status": it.status.value if it.status else None, "next_plan": it.next_plan}
                                for it in doc.items],
            "issues": doc.issues, "requests": doc.requests, "summary": doc.summary, "original_text": raw,
            "other_reports": sorted(x.source_file for x in docs if x is not doc)}
    lines = [f"**{doc.source_file}** ({TYPE_LABEL[doc.report_type]} · {doc.period.start}~{doc.period.end})"]
    lines += [f"- `{it.task or '?'}` {it.task_text}: {pct(it.progress)} {it.status.value if it.status else ''}"
              for it in doc.items] or ["- 추출된 태스크 항목 없음"]
    lines += [f"- 이슈: {x}" for x in doc.issues] + [f"- 요청: {x}" for x in doc.requests]
    if doc.summary:
        lines.append(f"- 총평: {doc.summary}")
    return ToolResult("report_summary", f"{doc.source_file} 요약", data, "\n".join(lines))


def persona_view(ctx: Ctx, a: Args) -> ToolResult:
    r = ctx.result
    ins = next((i for i in r.insights if i.persona_id == a.persona), None)
    if ins is None:
        ids = ", ".join(f"{p.id}({p.name})" for p in ctx.personas)
        return ToolResult("persona_view", "페르소나 인사이트", {}, "",
                          clarify=f"어느 관점으로 볼까요? 활성 페르소나: {ids or '없음'}")
    data = {"persona": ins.persona_name, "summary": ins.summary,
            "risks": [{"target": x.target, "detail": x.detail, "severity": x.severity} for x in ins.risks],
            "actions": [{"action": x.action, "owner": x.owner, "due": x.due} for x in ins.actions],
            "generated_by": ins.mode}
    lines = [f"**{ins.icon} {ins.persona_name} 관점**"] + [f"- {s}" for s in ins.summary]
    lines += ["", "**차주 액션 플랜**"] + [f"{n}. {x.action} — {x.owner} · {x.due}" for n, x in
                                         enumerate(ins.actions, 1)]
    return ToolResult("persona_view", f"{ins.persona_name} 관점", data, "\n".join(lines))


# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ToolSpec:
    fn: Callable[[Ctx, Args], ToolResult]
    description: str


TOOLS: dict[str, ToolSpec] = {
    "overview": ToolSpec(overview, "전체 현황 요약 (KPI, 프로젝트별 상태). 대상이 없거나 '전반적으로 어때' 같은 질문"),
    "project_summary": ToolSpec(project_summary, "특정 프로젝트 상황 요약: 진행도·지연 태스크·이슈·투입 인원 (projects 필요)"),
    "project_gantt": ToolSpec(project_gantt, "프로젝트 간트 차트 표시 (projects 없으면 전체)"),
    "project_staffing": ToolSpec(project_staffing, "특정 프로젝트의 인원 배정·월별 투입 M/M·담당 태스크 (projects 필요)"),
    "person_status": ToolSpec(person_status, "특정 인원의 월별 투입률·포화도·담당 태스크·보고 제출 (person 필요, month 선택)"),
    "saturation": ToolSpec(saturation, "월별 과부하·여유 인원, 직무별 가용 M/M (month 선택, level=과부하|여유 선택)"),
    "delays": ToolSpec(delays, "지연·보류 태스크와 지연 프로젝트 목록 (projects 선택)"),
    "report_status": ToolSpec(report_status, "주간보고 제출·미제출 현황, LLM 처리·저신뢰 문서"),
    "issues": ToolSpec(issues, "보고서에 적힌 이슈·리스크·요청사항 (projects 또는 person으로 필터 선택)"),
    "report_summary": ToolSpec(report_summary, "특정 보고서(작성자 또는 프로젝트 PM 보고)의 최신 내용 요약"),
    "persona_view": ToolSpec(persona_view, "HR/PM/BU 등 직무 페르소나 관점 인사이트·액션 플랜 (persona 필요)"),
}


def run_tool(name: str, ctx: Ctx, args: Args) -> ToolResult:
    return TOOLS[name].fn(ctx, args)
