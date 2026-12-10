"""챗봇: 질문 → ① 계획(어떤 조회 기능을 쓸지) → ② 조회 → ③ 답변 작성.

- ① 계획: chat 모델이 JSON으로 기능·대상을 고른다. LLM이 없거나 실패하면 키워드·이름 규칙으로 고른다.
- ② 조회: core.chat.tools — 이미 계산된 파이프라인 결과에서 수치·표·차트만 꺼낸다 (LLM 없음).
- ③ 답변: chat 모델이 조회 결과(JSON)만 근거로 답을 쓴다. 실패하면 기능별 템플릿 문장을 그대로 쓴다.
질문 하나에 LLM 최대 2회 호출, 같은 질문·데이터면 캐시를 재사용한다.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from core.chat.entities import Entities, extract, find_projects
from core.chat.tools import TOOLS, Args, Ctx, ToolResult, run_tool
from core.config import AppConfig
from core.llm.client import LLMClient, get_client
from core.llm.providers.base import LLMError

log = logging.getLogger(__name__)
MAX_CALLS = 3
HISTORY_TURNS = 3

INTENTS: list[tuple[str, re.Pattern]] = [(k, re.compile(p, re.I)) for k, p in [
    ("project_gantt", r"간트|gantt|일정표|타임라인|차트|그래프"),
    ("project_staffing", r"인원|인력|배정|배치|투입|누가|멤버|팀원|담당자|구성원"),
    ("saturation", r"과부하|여유|포화|가용|한가|바쁜|과중|투입률|빈\s*사람"),
    ("delays", r"지연|늦|밀린|밀려|뒤처|보류"),
    ("report_status", r"미제출|제출|안\s*낸|안\s*올린|누락"),
    ("report_summary", r"보고서?\s*(내용|요약)|주간\s*보고|일일\s*보고|보고\s*내용|보고서"),
    ("issues", r"이슈|리스크|문제|요청|건의|애로|위험"),
    ("project_summary", r"상황|현황|요약|진행|어때|어떤가|상태|어떻게\s*되|브리핑"),
    ("overview", r"전체|전반|종합|모든\s*프로젝트|프로젝트들"),
]]
FOLLOW_UP_RE = re.compile(r"^(그|거기|해당|이|저)\s|그\s*프로젝트|그\s*사람|해당|거기|그거|걔|그\s*분|그\s*쪽")
GLOBAL_TOOLS = ("saturation", "delays", "report_status", "overview", "issues")   # 대상 없이도 전체를 답하는 기능
DOMAIN_RE = re.compile(r"프로젝트|인력|인원|직원|팀|보고|태스크|업무|일정|M/?M|투입|진척|진행도|고객|납기|PM|HR|BU")
HELP_TEXT = """이 어시스턴트는 분석된 HR·프로젝트 데이터에 대한 질문에 답합니다. 예를 들어:
- "P03 상황 요약해줘" · "상담 플랫폼 간트차트 보여줘" · "P03 인원은 어떻게 배정돼 있어?"
- "12월 과부하 인원은?" · "이서연 이번 달 투입 현황" · "지연된 태스크 뭐 있어?"
- "이번 주 보고 안 낸 사람 있어?" · "최지우 최근 주간보고 요약해줘" · "HR 관점에서 재배치 제안해줘"
"""
SINGLE_PROJECT_TOOLS = ("project_summary", "project_staffing")
PROJECT_TOOLS = ("project_gantt", "project_staffing", "delays", "issues", "report_summary", "project_summary")

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "calls": {"type": "array", "items": {"type": "object", "properties": {
            "tool": {"type": "string", "enum": list(TOOLS)},
            "projects": {"type": "array", "items": {"type": "string"}},
            "person": {"type": ["string", "null"]},
            "month": {"type": ["string", "null"]},
            "persona": {"type": ["string", "null"]},
            "level": {"type": ["string", "null"], "enum": ["과부하", "여유", None]},
        }, "required": ["tool"]}},
        "clarify": {"type": ["string", "null"]},
    },
    "required": ["calls"],
}

ANSWER_SYSTEM = """당신은 SW 회사의 HR·프로젝트 관리 어시스턴트입니다. 사용자의 질문에 한국어로 답합니다.

규칙
- 반드시 아래 [조회 결과] JSON에 있는 사실과 숫자만 사용합니다. 없는 내용은 추측하지 말고 "데이터에 없다"고 말합니다.
- 숫자(진행도 %, M/M, 일수, 날짜)는 조회 결과의 값을 그대로 씁니다. 새로 계산하지 않습니다.
- 첫 문장에 질문에 대한 결론을 말하고, 근거는 3~7개의 짧은 bullet로 정리합니다. 전체 10줄 이내.
- 차트·표는 답변 아래에 자동으로 표시됩니다('화면에 함께 표시' 항목). 그 이름으로 한 번만 언급하고 내용을 다시 나열하지 않습니다.
- 인력 여유를 판단할 때는 해당 프로젝트 투입만이 아니라 전체 프로젝트 합계(all_projects_total_by_month, free_mm_by_month)를 봅니다.
- 위험 신호(지연, 과부하, 미제출)가 있으면 짧은 다음 행동 제안 1개를 마지막에 덧붙입니다.
- JSON 키 이름(영문 필드명)은 답변에 쓰지 않고 우리말로 풀어 씁니다.
- 마크다운을 쓰되 제목(#)은 쓰지 않습니다. M/M, %p 같은 단위를 유지합니다."""


@dataclass
class Memory:
    """후속 질문("그 프로젝트 인원은?")을 위해 직전 대상 기억."""
    projects: list[str] = field(default_factory=list)
    person: str | None = None


@dataclass
class Turn:
    question: str
    answer: str


@dataclass
class ChatReply:
    text: str
    results: list[ToolResult]
    plan_mode: str                  # llm:<model> | rule
    answer_mode: str                # llm:<model> | rule
    note: str | None = None
    calls: list[tuple[str, Args]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# ① 계획
# ---------------------------------------------------------------------------
def rule_plan(question: str, ent: Entities, mem: Memory) -> list[tuple[str, Args]]:
    hits = [k for k, rx in INTENTS if rx.search(question)]
    level = "과부하" if re.search(r"과부하|과중|바쁜", question) else (
        "여유" if re.search(r"여유|가용|한가|빈\s*사람", question) else None)
    if ent.persona:
        return [("persona_view", Args(persona=ent.persona))]

    projects, people = list(ent.projects), list(ent.people)
    pronoun = bool(FOLLOW_UP_RE.search(question))
    global_ask = any(h in GLOBAL_TOOLS for h in hits) or "전체" in question
    short_follow = (len(question) <= 20 and not global_ask
                    and (any(h in ("project_gantt", "project_staffing") for h in hits)
                         or ("project_summary" in hits and re.search(r"상황|현황|진행|상태|요약", question))))
    if not projects and not people and (pronoun or short_follow) and (mem.projects or mem.person):
        projects, people = list(mem.projects), [mem.person] if mem.person else []
        if projects and people:                     # 마지막 대상이 둘 다면 질문 유형으로 고름
            people = [] if any(h in hits for h in ("project_gantt", "project_staffing", "delays")) else people

    if people and not projects:
        p = people[0]
        if "report_summary" in hits and "report_status" not in hits:
            return [("report_summary", Args(person=p))]
        if "issues" in hits:
            return [("issues", Args(person=p))]
        return [("person_status", Args(person=p, month=ent.month))]

    if projects:
        chosen = [h for h in hits if h in PROJECT_TOOLS]
        if "saturation" in hits and "project_staffing" not in chosen:
            chosen.append("project_staffing")
        if not chosen:
            chosen = ["project_summary"]
        args = Args(projects=projects, month=ent.month)
        return [(t, args) for t in chosen[:MAX_CALLS]]

    for tool in ("saturation", "delays", "report_status", "issues", "project_gantt", "project_staffing"):
        if tool in hits:
            return [(tool, Args(month=ent.month, level=level))]
    if set(hits) - {"project_summary"} or DOMAIN_RE.search(question) or re.search(r"현황|상황|요약", question):
        return [("overview", Args())]
    return []                                       # 데이터와 무관한 질문 → 도움말


def _plan_prompt(question: str, ctx: Ctx, history: list[Turn], mem: Memory) -> tuple[str, str]:
    r = ctx.result
    tools = "\n".join(f"- {k}: {v.description}" for k, v in TOOLS.items())
    system = f"""당신은 질문을 조회 기능 호출로 바꾸는 라우터입니다. 답변은 쓰지 말고 JSON만 출력합니다.

[조회 기능]
{tools}

[대상 값 규칙]
- projects: 프로젝트 코드 배열 (예: ["P03"]). 이름·축약으로 말해도 코드로 바꿉니다.
- person: 아래 인력 이름 중 하나. month: "YYYY-MM" (기준일 {ctx.base}, 데이터 기간 {min(l.month for l in r.loads)}~{max(l.month for l in r.loads)}; "이번 달"={ctx.base_month})
- persona: 아래 페르소나 id. level: "과부하" | "여유" | null
- 후속 질문("그 프로젝트", "그 사람")만 [직전 대상]을 사용합니다. "지연된 거 뭐 있어?"처럼 대상을 말하지 않은 전체 질문은 projects를 비웁니다.
- 한 질문에 여러 요청이 있으면 calls를 최대 {MAX_CALLS}개까지 나눕니다. 필요한 대상을 알 수 없으면 calls를 비우고 clarify에 되묻는 문장을 씁니다.

[프로젝트] {"; ".join(f"{p.code} {p.name}({p.category})" for p in r.hr.projects)}
[인력] {", ".join(f"{e.name}({e.job})" for e in r.hr.employees)}
[페르소나] {", ".join(f"{p.id}={p.name}" for p in ctx.personas) or "없음"}"""
    hist = "\n".join(f"사용자: {t.question}\n어시스턴트: {t.answer[:200]}" for t in history[-HISTORY_TURNS:])
    user = (f"[최근 대화]\n{hist or '(없음)'}\n\n[직전 대상] projects={mem.projects}, person={mem.person}\n\n"
            f"[질문] {question}")
    return system, user


def llm_plan(client: LLMClient, question: str, ctx: Ctx, history: list[Turn], mem: Memory, ent: Entities
             ) -> tuple[list[tuple[str, Args]], str | None, str]:
    system, user = _plan_prompt(question, ctx, history, mem)
    resp = client.generate_json(system, user, PLAN_SCHEMA)
    data = resp.data or {}
    r = ctx.result
    codes = {p.code for p in r.hr.projects}
    names = {e.name for e in r.hr.employees}
    months = {l.month for l in r.loads}
    persona_ids = {p.id for p in ctx.personas}
    calls = []
    for c in (data.get("calls") or [])[:MAX_CALLS]:
        tool = c.get("tool")
        if tool not in TOOLS:
            continue
        projects = []
        for ref in c.get("projects") or []:
            ref = str(ref).strip().upper() if re.fullmatch(r"[Pp]\d{2}", str(ref).strip()) else str(ref)
            projects += [ref] if ref in codes else find_projects(ref, r.hr)
        person = c.get("person") if c.get("person") in names else None
        month = c.get("month") if c.get("month") in months else None
        persona = c.get("persona") if c.get("persona") in persona_ids else None
        if tool in GLOBAL_TOOLS and not ent.projects and not FOLLOW_UP_RE.search(question):
            projects = []                        # "지연된 태스크 뭐 있어?" 같은 전체 질문에 직전 대상을 끌어오지 않음
        args = Args(projects=list(dict.fromkeys(projects)) or (ent.projects if tool in PROJECT_TOOLS else []),
                    person=person or (ent.people[0] if ent.people and tool in ("person_status", "issues",
                                                                               "report_summary") else None),
                    month=month or ent.month, persona=persona or ent.persona,
                    level=c.get("level") if c.get("level") in ("과부하", "여유") else None)
        calls.append((tool, args))
    return calls, data.get("clarify"), resp.model


# ---------------------------------------------------------------------------
# ③ 답변
# ---------------------------------------------------------------------------
CHART_DESC = {"project_gantt": "간트 차트", "progress_trend": "주차별 계획/실적 진행도 추이 차트",
              "people_gantt": "인원별 프로젝트 투입 간트 차트", "saturation_heatmap": "인원×월 포화도 히트맵",
              "progress_bullet": "프로젝트별 계획 vs 실적 막대 차트"}


def compose_prompt(question: str, results: list[ToolResult], history: list[Turn], base) -> str:
    payload = []
    for r in results:
        if r.clarify:
            continue
        item = {"기능": r.tool, "제목": r.title, "결과": r.data}
        shown = [CHART_DESC.get(c.kind, c.kind) for c in r.charts] + [f"표: {t.title}" for t in r.tables]
        if shown:
            item["화면에 함께 표시"] = shown
        payload.append(item)
    hist = "\n".join(f"사용자: {t.question}" for t in history[-HISTORY_TURNS:])
    return (f"[기준일] {base}\n[최근 질문]\n{hist or '(없음)'}\n\n[질문] {question}\n\n"
            f"[조회 결과]\n{json.dumps(payload, ensure_ascii=False, default=str, indent=1)}")


def template_answer(results: list[ToolResult]) -> str:
    parts = [r.clarify if r.clarify else r.text for r in results]
    return "\n\n".join(p for p in parts if p)


# ---------------------------------------------------------------------------
def answer(question: str, ctx: Ctx, cfg: AppConfig, history: list[Turn] | None = None,
           mem: Memory | None = None, client: LLMClient | None = None, use_llm: bool = True) -> ChatReply:
    history = history or []
    mem = mem if mem is not None else Memory()
    months = sorted({l.month for l in ctx.result.loads})
    ent = extract(question, ctx.result.hr, ctx.base, months, ctx.personas)
    if client is None and use_llm:
        client = get_client(cfg, "chat")
    notes = []

    # ① 계획
    calls, clarify, plan_mode = None, None, "rule"
    if client is not None:
        try:
            calls, clarify, model = llm_plan(client, question, ctx, history, mem, ent)
            plan_mode = f"llm:{model}"
        except LLMError as e:
            notes.append(f"질문 해석 LLM 실패 → 규칙으로 해석 ({str(e)[:80]})")
            calls = None
    if not calls:
        if clarify and plan_mode != "rule":
            return ChatReply(clarify, [], plan_mode, "rule", calls=[])
        calls = rule_plan(question, ent, mem)
        plan_mode = "rule"
        if not calls:
            return ChatReply(HELP_TEXT, [], plan_mode, "rule", "; ".join(notes) or None, [])

    # ② 조회 — 프로젝트 하나만 받는 기능은 프로젝트별로 나눠 실행
    calls = [(t, replace(a, projects=[c])) if t in SINGLE_PROJECT_TOOLS and len(a.projects) > 1 else (t, a)
             for t, a in calls for c in (a.projects if t in SINGLE_PROJECT_TOOLS and len(a.projects) > 1 else [None])]
    calls = calls[:MAX_CALLS + 1]
    results = [run_tool(t, ctx, a) for t, a in calls]
    for t, a in calls:
        if a.projects:
            mem.projects = a.projects
        if a.person:
            mem.person = a.person
    if all(r.clarify for r in results):
        return ChatReply(template_answer(results), results, plan_mode, "rule", calls=calls)

    # ③ 답변
    text, answer_mode = None, "rule"
    if client is not None:
        try:
            resp = client.generate_text(ANSWER_SYSTEM, compose_prompt(question, results, history, ctx.base))
            text, answer_mode = resp.text.strip(), f"llm:{resp.model}"
        except LLMError as e:
            notes.append(f"답변 LLM 실패 → 템플릿 답변 ({str(e)[:80]})")
    if not text:
        text = template_answer(results)
    return ChatReply(text, results, plan_mode, answer_mode, "; ".join(notes) or None, calls)


def make_ctx(result, personas, reports_dir: Path) -> Ctx:
    return Ctx(result=result, personas=personas, reports_dir=reports_dir)
