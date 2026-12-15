"""페르소나 엔진 — 같은 분석 결과를 직무 관점별 인사이트 + 액션 플랜으로 해석.

두 모드의 출력 형식은 동일하다 (PersonaInsight: 요약 3줄 · 리스크 · 액션 플랜).
- LLM 모드: 판단 역할 모델(config.llm.models.reasoning)에 페르소나 md 본문을 시스템 프롬프트로,
            focus에 해당하는 지표 JSON을 입력으로 넣는다. 페르소나 1개당 1회 호출, 입력이 같으면 캐시 재사용.
- 규칙 모드: llm.enabled=false · persona_insights=false · rule_only · 키 없음 · LLM 실패 시.
            focus 지표로 템플릿 문장을 만든다 (토큰 0).
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.config import AppConfig
from core.llm.client import LLMClient, get_client
from core.llm.providers.base import LLMUnavailable
from core.persona.loader import FOCUS_KEYS, Persona, load_personas

if TYPE_CHECKING:                                    # 순환 import 방지 (pipeline → engine)
    from core.pipeline import PipelineResult

log = logging.getLogger(__name__)

Severity = Literal["높음", "중간", "낮음"]
MAX_ITEMS = 6
WEEKDAYS = "월화수목금토일"


class Risk(BaseModel):
    model_config = ConfigDict(extra="ignore")
    target: str
    detail: str
    severity: Severity = "중간"


class Action(BaseModel):
    model_config = ConfigDict(extra="ignore")
    action: str
    owner: str = ""
    due: str = ""


class PersonaInsight(BaseModel):
    persona_id: str
    persona_name: str
    icon: str = "🧭"
    focus: list[str] = Field(default_factory=list)
    mode: str = "rule"                       # rule | llm:<provider>/<model>
    cached: bool = False
    generated_at: datetime
    base_date: date
    summary: list[str] = Field(default_factory=list)
    risks: list[Risk] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    note: str | None = None                  # LLM 실패로 규칙 모드 전환 등


class _LLMOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    summary: list[str]
    risks: list[Risk]
    actions: list[Action]


RESPONSE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "summary": {"type": "array", "items": {"type": "string"}, "description": "핵심 요약 3줄"},
        "risks": {"type": "array", "items": {
            "type": "object",
            "properties": {"target": {"type": "string"}, "detail": {"type": "string"},
                           "severity": {"type": "string", "enum": ["높음", "중간", "낮음"]}},
            "required": ["target", "detail", "severity"], "additionalProperties": False}},
        "actions": {"type": "array", "items": {
            "type": "object",
            "properties": {"action": {"type": "string"}, "owner": {"type": "string"},
                           "due": {"type": "string", "description": "MM/DD(요일)"}},
            "required": ["action", "owner", "due"], "additionalProperties": False}},
    },
    "required": ["summary", "risks", "actions"],
    "additionalProperties": False,
}

COMMON_RULES = """
# 공통 작성 규칙 (시스템)
- 입력으로 주어진 분석 데이터(JSON)의 사실과 수치만 사용합니다. 데이터에 없는 사람·프로젝트·수치를 만들지 않습니다.
- summary는 정확히 3개 문장, risks와 actions는 각각 최대 {max_items}개, 중요한 것부터 나열합니다.
- 비율은 %(소수점 없이 또는 1자리), M/M은 0.25 단위 그대로 표기합니다.
- action의 due는 기준일 이후 날짜를 'MM/DD(요일)' 형식으로 씁니다. 기본은 차주 금요일 {due}입니다.
- 한국어 업무 문체(~합니다/~필요)로 간결하게 씁니다.
"""


# ---------------------------------------------------------------------------
# 지표 → 페르소나 입력 컨텍스트
# ---------------------------------------------------------------------------
def _pct(x: float | None) -> str:
    return "-" if x is None else f"{x * 100:.1f}%"


def next_friday(base: date) -> date:
    return base + timedelta(days=(4 - base.weekday()) % 7 or 7)


def fmt_day(d: date) -> str:
    return f"{d:%m/%d}({WEEKDAYS[d.weekday()]})"


def _months_from(result: "PipelineResult", n: int) -> list[str]:
    cur = f"{result.run.base_date:%Y-%m}"
    return sorted({l.month for l in result.loads if l.month >= cur})[:n]


def _pm_name(result: "PipelineResult", code: str | None) -> str:
    emps = {e.emp_id: e.name for e in result.hr.employees}
    proj = next((p for p in result.hr.projects if p.code == code), None)
    return emps.get(proj.pm_id, "담당 PM") if proj else "담당 PM"


def reallocation_candidates(result: "PipelineResult", month: str) -> list[dict]:
    """과부하 인원별: 초과 M/M, 투입 프로젝트, 같은 직무 여유 인원(가용 M/M 큰 순)."""
    cur = [l for l in result.loads if l.month == month]
    out = []
    for o in sorted((l for l in cur if l.level == "과부하"), key=lambda l: -l.total_mm):
        cands = sorted((l for l in cur if l.job == o.job and l.emp_id != o.emp_id and l.total_mm <= 0.75),
                       key=lambda l: l.total_mm)
        out.append({"name": o.name, "job": o.job, "total_mm": o.total_mm, "excess_mm": round(o.total_mm - 1.0, 2),
                    "projects": o.by_project,
                    "candidates": [{"name": c.name, "available_mm": round(1.0 - c.total_mm, 2),
                                    "projects": c.by_project} for c in cands]})
    return out


def build_context(result: "PipelineResult", focus: list[str]) -> dict:
    base = result.run.base_date
    month = f"{base:%Y-%m}"
    months = _months_from(result, 3)
    ctx: dict = {
        "base_date": base.isoformat(),
        "projects": [{"code": p.code, "name": p.name, "category": p.category, "pm": p.pm, "end": p.end.isoformat(),
                      "planned": _pct(p.planned), "actual": _pct(p.actual), "gap": _pct(p.gap),
                      "slip_days": p.slip_days, "flag": p.flag,
                      "delayed_tasks": f"{p.n_delayed}/{p.n_tasks}"} for p in result.projects],
    }
    if "schedule" in focus:
        bad = sorted((t for t in result.tasks if t.flag in ("지연", "보류", "주의")), key=lambda t: -t.gap)
        ctx["delayed_tasks"] = [{"task_id": t.task_id, "name": t.name, "assignee": t.assignee,
                                 "planned": _pct(t.planned), "actual": _pct(t.actual), "slip_days": t.slip_days,
                                 "flag": t.flag, "end": t.end.isoformat()} for t in bad[:12]]
    if "saturation" in focus:
        cur = [l for l in result.loads if l.month == month and l.level in ("과부하", "여유")]
        ctx["saturation_current_month"] = [{"name": l.name, "job": l.job, "total_mm": l.total_mm, "level": l.level,
                                            "by_project": l.by_project} for l in cur]
        ctx["saturation_forecast"] = [a.model_dump() for a in result.alerts]
    if "allocation" in focus:
        ctx["reallocation"] = reallocation_candidates(result, month)
    if "allocation" in focus or "capacity" in focus:
        ctx["capacity_by_job"] = [c.model_dump() for c in result.capacity if c.month in months]
    if "report_missing" in focus:
        ctx["missing_reports"] = missing_by_target(result)
        ctx["low_confidence_docs"] = [{"file": r.source_file, "confidence": r.confidence, "parser": r.parser}
                                      for r in result.reports if r.confidence < 0.7]
    if "issues" in focus:
        recent = [i for i in result.normalized.issues if i.as_of >= base - timedelta(days=13)]
        seen, items = set(), []
        for i in sorted(recent, key=lambda i: i.as_of, reverse=True):
            if i.text not in seen:
                seen.add(i.text)
                items.append({"as_of": i.as_of.isoformat(), "author": i.author, "project": i.project, "text": i.text})
        ctx["recent_issues"] = items[:12]
    if "conflicts" in focus:
        ctx["report_conflicts"] = [
            {"task_id": tid, "adopted": _pct(tp.actual), "adopted_from": tp.source_file,
             "others": [{"file": c.source_file, "progress": _pct(c.progress)} for c in tp.conflicts]}
            for tid, tp in result.normalized.tasks.items() if tp.conflicts]
    if "delivery" in focus:
        ctx["external_projects"] = []
        for p in result.projects:
            if "외부" not in p.category:
                continue
            slip = p.slip_days or 0
            ctx["external_projects"].append({
                "code": p.code, "name": p.name, "pm": p.pm, "end": p.end.isoformat(),
                "days_left": (p.end - base).days, "planned": _pct(p.planned), "actual": _pct(p.actual),
                "slip_days": p.slip_days, "expected_end": (p.end + timedelta(days=max(slip, 0))).isoformat(),
                "flag": p.flag})
    return ctx


# ---------------------------------------------------------------------------
# 규칙(템플릿) 모드
# ---------------------------------------------------------------------------
def _short_job(job: str) -> str:
    return {"AI에이전트 개발": "AI", "백엔드 개발": "백엔드", "프론트엔드 개발": "프론트", "PM": "PM"}.get(job, job)


def _mon(ym: str) -> str:
    return f"{int(ym[5:7])}월"


def _proj_mm(by_project: dict[str, float]) -> str:
    return ", ".join(f"{k} {v:g}" for k, v in by_project.items())


def _rule_saturation(result, ctx, persona, due) -> tuple[list, list, list]:
    month = result.run.base_date.strftime("%Y-%m")
    cur = ctx["saturation_current_month"]
    over = sorted((l for l in cur if l["level"] == "과부하"), key=lambda l: -l["total_mm"])
    under = sorted((l for l in cur if l["level"] == "여유"), key=lambda l: l["total_mm"])
    streak = {(a["emp_id"], a["level"]): a["consecutive"] for a in ctx["saturation_forecast"]}
    names = {e.name: e.emp_id for e in result.hr.employees}
    s, r, a = [], [], []
    if over:
        over_txt = ", ".join(f"{l['name']} {l['total_mm']:g}" for l in over)    # Python 3.11 호환 (중첩 따옴표 X)
        s.append(f"{_mon(month)} 과부하 {len(over)}명({over_txt} M/M), "
                 f"여유 {len(under)}명입니다.")
    else:
        s.append(f"{_mon(month)} 과부하 인원은 없고, 여유 {len(under)}명입니다.")
    for l in over:
        n = streak.get((names.get(l["name"]), "과부하"), 1)
        r.append(Risk(target=l["name"], severity="높음" if n >= 2 or l["total_mm"] >= 1.5 else "중간",
                      detail=f"{_short_job(l['job'])} · {_mon(month)} {l['total_mm']:g} M/M 과부하 ({_proj_mm(l['by_project'])})"
                             + (f", {n}개월 연속" if n >= 2 else "")))
        a.append(Action(action=f"{l['name']} 1:1 면담 — 업무 우선순위·초과 투입 조정 협의", owner=persona.owner_label,
                        due=fmt_day(due)))
    for l in under:
        r.append(Risk(target=l["name"], severity="낮음",
                      detail=f"{_short_job(l['job'])} · {_mon(month)} {l['total_mm']:g} M/M — 지원 투입 가능 인력"))
    future = [x for x in ctx["saturation_forecast"] if x["level"] == "여유" and x["consecutive"] == 0]
    if future:
        s.append(f"향후 3개월 여유 예상 {len(future)}명({', '.join(x['name'] for x in future[:4])}"
                 f"{' 외' if len(future) > 4 else ''}) — 신규 프로젝트 배정 계획이 필요합니다.")
    return s, r, a


def _rule_allocation(result, ctx, persona, due) -> tuple[list, list, list]:
    s, r, a = [], [], []
    for o in ctx["reallocation"]:
        if o["candidates"]:
            c = o["candidates"][0]
            shared = [p for p in o["projects"] if p in c["projects"]]
            proj = shared[0] if shared else min(o["projects"], key=o["projects"].get)
            move = min(o["excess_mm"], c["available_mm"])
            s.append(f"{o['name']}({_short_job(o['job'])}) 초과 {o['excess_mm']:g} M/M는 같은 직무 {c['name']}"
                     f"(가용 {c['available_mm']:g} M/M)에게 이관을 검토합니다.")
            a.append(Action(action=f"{o['name']}의 {proj} 투입 {move:g} M/M를 {c['name']}에게 이관 검토",
                            owner=f"{persona.owner_label} · {_pm_name(result, proj)}", due=fmt_day(due)))
        else:
            r.append(Risk(target=o["name"], severity="높음",
                          detail=f"같은 직무({_short_job(o['job'])}) 여유 인원 없음 — 일정 조정 또는 외부 충원 검토 필요"))
            a.append(Action(action=f"{o['name']} 초과분 {o['excess_mm']:g} M/M 해소 방안(일정 조정·충원) 결정",
                            owner=persona.owner_label, due=fmt_day(due)))
    months = sorted({c["month"] for c in ctx["capacity_by_job"]})
    if len(months) > 1:
        nxt = months[1]
        caps = [c for c in ctx["capacity_by_job"] if c["month"] == nxt and c["available_mm"] > 0]
        if caps:
            s.append(f"{_mon(nxt)} 직무별 가용 M/M: " + " · ".join(f"{_short_job(c['job'])} {c['available_mm']:g}"
                                                             for c in caps) + ".")
    return s, r, a


def missing_by_target(result: "PipelineResult") -> list[dict]:
    """제출 대상별 미제출 주차 묶음 (한 번도 안 낸 대상·최근 주 미제출 우선)."""
    subs = [x for x in result.normalized.submissions if x.expected]
    if not subs:
        return []
    last = max(x.week_end for x in subs)
    by: dict[tuple[str, str], list] = {}
    for x in subs:
        by.setdefault((x.kind, x.who), []).append(x)
    out = []
    for (kind, who), xs in by.items():
        miss = sorted(x.week_end for x in xs if x.source_file is None)
        if not miss:
            continue
        out.append({"who": who, "kind": "개인 주간보고" if kind == "personal_weekly" else "PM 주간보고",
                    "missing_weeks": [d.isoformat() for d in miss], "expected_weeks": len(xs),
                    "never_submitted": len(miss) == len(xs), "missing_latest_week": last in miss})
    return sorted(out, key=lambda m: (not m["never_submitted"], not m["missing_latest_week"], m["who"]))


def _rule_report_missing(result, ctx, persona, due) -> tuple[list, list, list]:
    s, r, a = [], [], []
    miss = ctx["missing_reports"]
    if miss:
        never = [m["who"] for m in miss if m["never_submitted"]]
        n_weeks = sum(len(m["missing_weeks"]) for m in miss)
        line = f"주간보고 미제출 {n_weeks}건(대상 {len(miss)}명/개)"
        if never:
            line += f", 이 중 {', '.join(never)}은(는) 대상 기간 내 한 번도 제출하지 않았습니다."
        else:
            line += f": {', '.join(m['who'] for m in miss[:4])}."
        s.append(line)
        for m in miss:
            weeks = ", ".join(w[5:] for w in m["missing_weeks"])
            if m["never_submitted"]:
                sev, detail = "높음", f"{m['kind']} {m['expected_weeks']}주 연속 미제출({weeks}) — 진행 상황 파악 불가"
            elif m["missing_latest_week"]:
                sev, detail = "중간", f"최근 주 {m['kind']} 미제출 (미제출 주: {weeks})"
            else:
                sev, detail = "낮음", f"{m['kind']} 미제출 이력 ({weeks})"
            r.append(Risk(target=m["who"], severity=sev, detail=detail))
            if sev != "낮음":
                a.append(Action(action=f"{m['who']} 보고 누락 사유 확인 및 제출 독려"
                                + (" (보고 대상 여부·업무 부담 점검 포함)" if m["never_submitted"] else ""),
                                owner=persona.owner_label, due=fmt_day(due)))
    else:
        s.append("최근 주간보고 누락은 없습니다.")
    if ctx["low_confidence_docs"]:
        r.append(Risk(target="보고서 품질", severity="낮음",
                      detail=f"시스템이 확실히 읽지 못한(추출 품질 낮은) 문서 {len(ctx['low_confidence_docs'])}건 — 원문 확인 권장"))
    return s, r, a


def _rule_schedule(result, ctx, persona, due) -> tuple[list, list, list]:
    s, r, a = [], [], []
    bad = [p for p in result.projects if p.flag in ("지연", "주의")]
    for p in sorted(bad, key=lambda p: -(p.slip_days or 0)):
        slip = f", 약 {p.slip_days}일 지연" if p.slip_days and p.slip_days > 0 else ""
        s.append(f"{p.code} {p.name}: 계획 {_pct(p.planned)} 대비 실적 {_pct(p.actual)}{slip}, "
                 f"지연·보류 태스크 {p.n_delayed}/{p.n_tasks}건입니다.")
        r.append(Risk(target=f"{p.code} {p.name}", severity="높음" if p.flag == "지연" else "중간",
                      detail=f"계획 {_pct(p.planned)} / 실적 {_pct(p.actual)} (차이 {p.gap * 100:+.1f}%p){slip}"))
    if not bad:
        s.append("모든 진행 프로젝트가 계획 대비 정상 범위입니다.")
    tasks = [t for t in result.tasks if t.flag in ("지연", "보류")]
    for t in sorted(tasks, key=lambda t: -t.gap)[:MAX_ITEMS - len(r)]:
        slip = f", 약 {t.slip_days}일 지연" if t.slip_days else ""
        r.append(Risk(target=f"{t.task_id} {t.name}", severity="높음" if t.flag == "지연" else "중간",
                      detail=f"{t.flag} · 계획 {_pct(t.planned)} / 실적 {_pct(t.actual)}{slip} (담당 {t.assignee})"))
    for t in sorted(tasks, key=lambda t: -t.gap * t.weight)[:3]:
        what = "보류 해소 일정과 재개 조건 확정" if t.flag == "보류" else "만회 계획 수립 및 일정 재산정"
        a.append(Action(action=f"{t.task_id} {t.name} {what} (담당 {t.assignee})",
                        owner=_pm_name(result, t.project_code), due=fmt_day(due)))
    return s, r, a


def _rule_issues(result, ctx, persona, due) -> tuple[list, list, list]:
    s, r, a = [], [], []
    keys = ("지연", "리스크", "부족", "차질", "의존", "보류", "요청", "병행", "불가")
    issues = ctx["recent_issues"]
    if issues:
        s.append(f"최근 2주 보고 이슈 {len(issues)}건 — 주요: {issues[0]['text'][:60]}")
    for i in issues[:4]:
        r.append(Risk(target=i["project"] or i["author"] or "-", severity="중간" if any(k in i["text"] for k in keys)
                      else "낮음", detail=f"[{i['as_of'][5:]}] {i['text']}"))
        if "요청" in i["text"]:
            a.append(Action(action=f"요청 사항 회신: {i['text'][:50]}", owner=_pm_name(result, i["project"])
                            if i["project"] else persona.owner_label, due=fmt_day(due)))
    return s, r, a


def _rule_conflicts(result, ctx, persona, due) -> tuple[list, list, list]:
    s, r, a = [], [], []
    for c in ctx["report_conflicts"]:
        others = ", ".join(f"{o['progress']}" for o in c["others"])
        r.append(Risk(target=c["task_id"], severity="낮음",
                      detail=f"보고 간 진척률 불일치: 채택 {c['adopted']} vs {others}"))
        a.append(Action(action=f"{c['task_id']} 진척률 사실 확인 (개인 보고 vs PM 보고)",
                        owner=_pm_name(result, c["task_id"][:3]), due=fmt_day(due)))
    if ctx["report_conflicts"]:
        s.append(f"개인·PM 보고 진척률 불일치 {len(ctx['report_conflicts'])}건은 사실 확인이 필요합니다.")
    return s, r, a


def _rule_delivery(result, ctx, persona, due) -> tuple[list, list, list]:
    s, r, a = [], [], []
    ext = [p for p in ctx["external_projects"] if p["flag"] != "완료"]
    late = [p for p in ext if (p["slip_days"] or 0) > 0 and p["expected_end"] > p["end"]]
    if late:
        s.append(f"외부 고객 프로젝트 {len(ext)}건 중 납기 리스크 {len(late)}건 — "
                 + ", ".join(f"{p['code']} +{p['slip_days']}일" for p in late) + ".")
    elif ext:
        s.append(f"외부 고객 프로젝트 {len(ext)}건 모두 납기 내 완료 예상입니다.")
    for p in sorted(late, key=lambda p: -p["slip_days"]):
        sev = "높음" if p["flag"] == "지연" or p["slip_days"] >= 21 else "중간"
        r.append(Risk(target=f"{p['code']} {p['name']}", severity=sev,
                      detail=f"종료일 {p['end']} · 일정 편차 +{p['slip_days']}일 → 예상 완료 {p['expected_end']} "
                             f"(실적 {p['actual']} / 계획 {p['planned']})"))
        if sev == "높음":
            a.append(Action(action=f"{p['code']} 고객사에 일정 리스크 사전 공유 (원인·만회 계획·다음 보고 시점)",
                            owner=f"{persona.owner_label} · {p['pm']}", due=fmt_day(due)))
    for p in ext:
        if 0 <= p["days_left"] <= 45 and p not in late:
            r.append(Risk(target=f"{p['code']} {p['name']}", severity="낮음",
                          detail=f"종료 {p['days_left']}일 전 · 실적 {p['actual']} — 검수·인도 일정 확인"))
            a.append(Action(action=f"{p['code']} 고객 검수·인도 일정 확정", owner=f"{persona.owner_label} · {p['pm']}",
                            due=fmt_day(due)))
    return s, r, a


def _rule_capacity(result, ctx, persona, due) -> tuple[list, list, list]:
    s, r, a = [], [], []
    caps = ctx["capacity_by_job"]
    months = sorted({c["month"] for c in caps})
    if not months:
        return s, r, a
    parts = []
    for m in months:
        rows = [c for c in caps if c["month"] == m and c["job"] != "PM" and c["available_mm"] > 0]
        parts.append(f"{_mon(m)} " + ("·".join(f"{_short_job(c['job'])} {c['available_mm']:g}" for c in rows) or "없음"))
    s.append("추가 투입 가능 M/M — " + " / ".join(parts) + ".")
    last = [c for c in caps if c["month"] == months[-1] and c["job"] != "PM"]
    total = sum(c["available_mm"] for c in last)
    if total >= 1.0:
        a.append(Action(action=f"{_mon(months[-1])}부터 가용 {total:g} M/M 기준 신규 수주 제안 범위 협의",
                        owner=persona.owner_label, due=fmt_day(due + timedelta(days=7))))
    return s, r, a


RULES = {"saturation": _rule_saturation, "allocation": _rule_allocation, "report_missing": _rule_report_missing,
         "schedule": _rule_schedule, "issues": _rule_issues, "conflicts": _rule_conflicts,
         "delivery": _rule_delivery, "capacity": _rule_capacity}


def rule_insight(persona: Persona, result: "PipelineResult", note: str | None = None) -> PersonaInsight:
    ctx = build_context(result, persona.focus)
    due = next_friday(result.run.base_date)
    summary, risks, actions = [], [], []
    for f in persona.focus:
        s, r, a = RULES[f](result, ctx, persona, due)
        summary += s
        risks += r
        actions += a
    order = {"높음": 0, "중간": 1, "낮음": 2}
    risks = sorted(risks, key=lambda x: order[x.severity])
    return PersonaInsight(persona_id=persona.id, persona_name=persona.name, icon=persona.icon, focus=persona.focus,
                          mode="rule", generated_at=datetime.now(), base_date=result.run.base_date,
                          summary=summary[:3], risks=risks[:MAX_ITEMS], actions=actions[:MAX_ITEMS], note=note)


# ---------------------------------------------------------------------------
# LLM 모드
# ---------------------------------------------------------------------------
def build_llm_prompt(persona: Persona, result: "PipelineResult") -> tuple[str, str]:
    due = next_friday(result.run.base_date)
    system = persona.body + "\n" + COMMON_RULES.format(max_items=MAX_ITEMS, due=fmt_day(due))
    ctx = build_context(result, persona.focus)
    focus = "\n".join(f"- {f}: {FOCUS_KEYS[f]}" for f in persona.focus)
    user = (f"기준일: {fmt_day(result.run.base_date)} {result.run.base_date.year}년\n"
            f"이번 분석에서 중점적으로 볼 지표:\n{focus}\n\n"
            f"분석 데이터(JSON):\n{json.dumps(ctx, ensure_ascii=False, indent=1)}")
    return system, user


def llm_insight(persona: Persona, result: "PipelineResult", client: LLMClient, refresh: bool = False) -> PersonaInsight:
    system, user = build_llm_prompt(persona, result)
    resp = client.generate_json(system, user, RESPONSE_SCHEMA, validate=_LLMOut.model_validate, refresh=refresh)
    out = _LLMOut.model_validate(resp.data)
    return PersonaInsight(persona_id=persona.id, persona_name=persona.name, icon=persona.icon, focus=persona.focus,
                          mode=f"llm:{resp.model}", cached=resp.cached, generated_at=datetime.now(),
                          base_date=result.run.base_date, summary=out.summary[:3],
                          risks=out.risks[:MAX_ITEMS], actions=out.actions[:MAX_ITEMS])


# ---------------------------------------------------------------------------
def use_llm(cfg: AppConfig) -> bool:
    return cfg.llm.persona_insights and cfg.llm.role_available("reasoning")


def generate_insight(persona: Persona, result: "PipelineResult", cfg: AppConfig, client: LLMClient | None = None,
                     refresh: bool = False) -> PersonaInsight:
    if client is None and use_llm(cfg):
        client = get_client(cfg, "reasoning")
    if client is None:
        return rule_insight(persona, result)
    try:
        return llm_insight(persona, result, client, refresh)
    except LLMUnavailable as e:
        log.warning("페르소나 %s LLM 실패 → 규칙 템플릿: %s", persona.id, e)
        return rule_insight(persona, result, note=f"LLM 호출 실패로 규칙 템플릿 사용 — {e}"[:300])


def generate_all(result: "PipelineResult", cfg: AppConfig, refresh: bool = False
                 ) -> tuple[list[PersonaInsight], list[str]]:
    personas, errors = load_personas(cfg.paths.personas)
    client = get_client(cfg, "reasoning") if use_llm(cfg) else None
    return [generate_insight(p, result, cfg, client, refresh) for p in personas], errors
