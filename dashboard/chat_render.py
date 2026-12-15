"""챗봇 답변의 차트 지정(core.chat.tools.Chart)을 대시보드 차트 함수로 그린다."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from core.chat.agent import ChatReply
from core.chat.tools import Chart
from core.pipeline import PipelineResult
from dashboard import charts
from dashboard.common import colors, project_names

TOOL_LABEL = {"overview": "전체 현황", "project_summary": "프로젝트 현황", "project_gantt": "간트",
              "project_staffing": "인력 배정", "person_status": "인원 현황", "saturation": "포화도",
              "delays": "지연", "report_status": "보고 제출", "issues": "이슈", "report_summary": "보고서 요약",
              "persona_view": "페르소나"}


def figure(chart: Chart, r: PipelineResult):
    cmap, pnames, base = colors(r), project_names(r), r.run.base_date
    p = chart.params
    if chart.kind == "project_gantt":
        codes = p.get("projects") or [x.code for x in r.projects]
        return charts.project_gantt([x for x in r.projects if x.code in codes],
                                    [t for t in r.tasks if t.project_code in codes], cmap, base,
                                    p.get("show_tasks", True))
    if chart.kind == "progress_trend":
        return charts.progress_trend(r.history, p["project"], cmap[p["project"]])
    if chart.kind == "progress_bullet":
        return charts.progress_bullet(r.projects)
    if chart.kind == "people_gantt":
        ids = p.get("emp_ids") or [e.emp_id for e in r.hr.employees]
        emps = [e for e in r.hr.employees if e.emp_id in ids]
        allocs = [a for a in r.hr.allocations if a.emp_id in ids
                  and (not p.get("projects") or a.project_code in p["projects"])]
        return charts.people_gantt(allocs, emps, cmap, pnames, base, r.loads)
    if chart.kind == "saturation_heatmap":
        ids = p.get("emp_ids")
        emps = [e for e in r.hr.employees if not ids or e.emp_id in ids]
        months = p.get("months") or sorted({l.month for l in r.loads})
        return charts.saturation_heatmap(r.loads, emps, months, f"{base:%Y-%m}", pnames)
    return None


def render_reply(reply: ChatReply, r: PipelineResult, key: str) -> None:
    st.markdown(reply.text)
    for i, res in enumerate(reply.results):
        for j, ch in enumerate(res.charts):
            try:
                fig = figure(ch, r)
            except Exception as e:                    # 데이터가 바뀌어 대상이 사라진 경우 등
                st.caption(f"차트를 그리지 못했습니다: {e}")
                continue
            if fig is not None:
                st.plotly_chart(fig, theme=None, config={"displayModeBar": False}, key=f"{key}_c{i}_{j}")
        for j, tb in enumerate(res.tables):
            if tb.rows:
                st.caption(tb.title)
                st.dataframe(pd.DataFrame(tb.rows), hide_index=True, key=f"{key}_t{i}_{j}")
    used = " · ".join(f"{TOOL_LABEL.get(t, t)}"
                      + (f"({', '.join(a.projects)})" if a.projects else "")
                      + (f"({a.person})" if a.person else "")
                      + (f"[{a.month}]" if a.month else "") for t, a in reply.calls)
    how = ("🟢 " + reply.answer_mode.removeprefix("llm:").split("/", 1)[-1]
           if reply.answer_mode.startswith("llm") else "⚪ 기본 답변(AI 미사용)")
    plan = "AI 질문 해석" if reply.plan_mode.startswith("llm") else "키워드 질문 해석"
    st.caption(f"🔎 {used or '도움말'} · {plan} · 답변 {how}")
    if reply.note:
        st.caption(f"⚠️ {reply.note}")
