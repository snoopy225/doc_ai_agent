"""AI 어시스턴트(챗봇): 대상 추출 · 규칙 해석 · 후속 질문 · 조회 결과 · LLM 경로(가짜 클라이언트) · 화면."""
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from core.chat.agent import HELP_TEXT, Memory, Turn, answer, make_ctx, rule_plan
from core.chat.entities import extract, find_month, find_projects
from core.chat.tools import Args, run_tool
from core.config import load_config
from core.llm.providers.base import LLMResponse, LLMUnavailable
from core.persona.loader import load_personas
from core.pipeline import load_result

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not (ROOT / "data/processed/pipeline_result.json").exists(),
                                reason="python -m core.pipeline 먼저 실행")


@pytest.fixture(scope="module")
def env():
    cfg = load_config()
    cfg.llm.enabled = False
    r = load_result(cfg.paths.processed)
    personas, _ = load_personas(cfg.paths.personas)
    return cfg, r, make_ctx(r, personas, cfg.paths.reports)


def plan(q, ctx, mem=None):
    months = sorted({l.month for l in ctx.result.loads})
    ent = extract(q, ctx.result.hr, ctx.base, months, ctx.personas)
    return [(t, a.projects, a.person, a.month, a.persona, a.level) for t, a in rule_plan(q, ent, mem or Memory())]


def test_entities(env):
    _, r, ctx = env
    assert find_projects("P03간트 보여줘", r.hr) == ["P03"]                 # 한글이 바로 붙어도 코드 인식
    assert find_projects("상담 플랫폼 일정", r.hr) == ["P03"]
    assert find_projects("문서 RAG 쪽 진행", r.hr) == ["P02"]
    assert find_projects("저신뢰 문서 있어?", r.hr) == []                    # 일반 단어로 오인식하지 않음
    months = sorted({l.month for l in r.loads})
    assert find_month("1월 여유 인원", date(2026, 12, 4), months) == "2027-01"
    assert find_month("다음 달", date(2026, 12, 4), months) == "2027-01"
    assert find_month("2026-11 투입", date(2026, 12, 4), months) == "2026-11"
    assert extract("HR 관점에서 제안해줘", r.hr, ctx.base, months, ctx.personas).persona == "HR"
    assert extract("HR 엑셀 언제 올렸어", r.hr, ctx.base, months, ctx.personas).persona is None


@pytest.mark.parametrize("q, tool, target", [
    ("P03 프로젝트 상황 요약해서 알려줘", "project_summary", ["P03"]),
    ("상담 플랫폼 간트차트 보여줘", "project_gantt", ["P03"]),
    ("P03 인원은 어떻게 배정되어 있어?", "project_staffing", ["P03"]),
    ("12월 과부하 인원은?", "saturation", []),
    ("이서연 이번 달 투입 현황 알려줘", "person_status", []),
    ("이번 주 보고 안 낸 사람 있어?", "report_status", []),
    ("HR 관점에서 재배치 제안해줘", "persona_view", []),
    ("최지우 최근 주간보고 내용 요약해줘", "report_summary", []),
    ("지연된 태스크 뭐 있어?", "delays", []),
    ("전체 현황 어때?", "overview", []),
])
def test_rule_plan(env, q, tool, target):
    calls = plan(q, env[2])
    assert calls[0][0] == tool and calls[0][1] == target


def test_follow_up_uses_memory_only_when_referring(env):
    ctx = env[2]
    mem = Memory(projects=["P03"])
    assert plan("그 프로젝트 인원은 어떻게 배정돼 있어?", ctx, mem)[0][:2] == ("project_staffing", ["P03"])
    assert plan("간트도 보여줘", ctx, mem)[0][:2] == ("project_gantt", ["P03"])
    assert plan("12월 과부하 인원은?", ctx, mem)[0][:2] == ("saturation", [])       # 전체 질문은 기억 안 씀
    assert plan("오늘 날씨 어때", ctx, mem) == []                                  # 무관한 질문 → 도움말


def test_answer_rule_mode(env):
    cfg, _, ctx = env
    mem, hist = Memory(), []
    rep = answer("P03 상황 요약해줘", ctx, cfg, hist, mem, use_llm=False)
    assert rep.answer_mode == "rule" and "P03" in rep.text and mem.projects == ["P03"]
    rep2 = answer("그 프로젝트 간트 보여줘", ctx, cfg, [Turn("P03 상황 요약해줘", rep.text)], mem, use_llm=False)
    assert rep2.results[0].charts[0].params["projects"] == ["P03"]
    assert answer("오늘 날씨 어때", ctx, cfg, use_llm=False).text == HELP_TEXT
    clar = answer("인원 배정 어떻게 돼 있어?", ctx, cfg, [], Memory(), use_llm=False)
    assert "프로젝트" in clar.text and not clar.results[0].charts                  # 대상 없으면 되묻기


def test_staffing_reports_free_capacity_across_projects(env):
    ctx = env[2]
    res = run_tool("project_staffing", ctx, Args(projects=["P01"]))
    free = res.data["members_with_free_capacity_by_month"]
    nxt = sorted(free)[1]                                       # 기준월 다음 달
    for entry in free[nxt]:
        name = entry.split("(")[0]
        load = next((l for l in ctx.result.loads if l.name == name and l.month == nxt), None)
        assert (load.total_mm if load else 0) <= 0.75           # 전체 프로젝트 합계 기준으로 여유
    assert res.tables and res.charts[0].kind == "people_gantt"


def test_report_status_lists_missing(env):
    res = run_tool("report_status", env[2], Args())
    missing = [s for s in env[1].normalized.submissions if s.source_file is None]
    assert len(res.data["missing"]) == len(missing)


class FakeClient:
    """LLMClient 흉내: 계획 JSON과 답변 텍스트를 정해 둔 값으로 반환."""
    def __init__(self, plan_data, text="LLM 답변", fail_text=False):
        self.plan_data, self.text, self.fail_text, self.prompts = plan_data, text, fail_text, []

    def generate_json(self, system, prompt, schema, **kw):
        self.prompts.append(prompt)
        return LLMResponse(text="", model="fake/m", data=self.plan_data)

    def generate_text(self, system, prompt, **kw):
        self.prompts.append(prompt)
        if self.fail_text:
            raise LLMUnavailable("fake down")
        return LLMResponse(text=self.text, model="fake/m")


def test_llm_plan_is_validated_and_answer_grounded(env):
    cfg, _, ctx = env
    client = FakeClient({"calls": [
        {"tool": "project_staffing", "projects": ["상담 플랫폼", "P01"]},       # 이름 → 코드, 프로젝트별로 나눔
        {"tool": "person_status", "person": "없는사람"},                       # 존재하지 않는 인물 → 비움 → 되묻기
        {"tool": "no_such_tool"}]})
    rep = answer("상담 플랫폼이랑 P01 인원 배치", ctx, cfg, client=client)
    assert [(t, a.projects) for t, a in rep.calls][:2] == [("project_staffing", ["P03"]), ("project_staffing", ["P01"])]
    assert rep.plan_mode == "llm:fake/m" and rep.answer_mode == "llm:fake/m" and rep.text == "LLM 답변"
    assert "members_with_free_capacity_by_month" in client.prompts[-1]           # 조회 결과를 근거로 전달


def test_llm_answer_failure_falls_back_to_template(env):
    cfg, _, ctx = env
    client = FakeClient({"calls": [{"tool": "overview"}]}, fail_text=True)
    rep = answer("전체 현황", ctx, cfg, client=client)
    assert rep.answer_mode == "rule" and "전체 현황" in rep.text and "답변 LLM 실패" in rep.note


def test_llm_clarify(env):
    cfg, _, ctx = env
    rep = answer("그거 어때?", ctx, cfg, client=FakeClient({"calls": [], "clarify": "어느 프로젝트인가요?"}))
    assert rep.text == "어느 프로젝트인가요?" and not rep.results


def test_chat_page_rule_mode():
    at = AppTest.from_file(str(ROOT / "views/chat.py"), default_timeout=60)
    at.session_state["llm_enabled"] = False
    at.run()
    assert not at.exception
    at.chat_input[0].set_value("P03 인원은 어떻게 배정돼 있어?").run()
    assert not at.exception
    assert len(at.chat_message) == 2 and len(at.dataframe) >= 1
    at.chat_input[0].set_value("그 프로젝트 간트 보여줘").run()
    assert not at.exception and len(at.chat_message) == 4


def test_llm_global_question_ignores_previous_project(env):
    cfg, _, ctx = env
    client = FakeClient({"calls": [{"tool": "delays", "projects": ["P03"]}]})   # LLM이 직전 대상을 잘못 끌어옴
    rep = answer("지연된 태스크 뭐 있어?", ctx, cfg, mem=Memory(projects=["P03"]), client=client)
    assert rep.calls[0][1].projects == []
    rep = answer("그 프로젝트 지연된 태스크는?", ctx, cfg, mem=Memory(projects=["P03"]), client=client)
    assert rep.calls[0][1].projects == ["P03"]
