"""2. 프로젝트 일정·진행 간트 — 프로젝트/태스크 일정 + 실적 채움 + 기준일선, 프로젝트별 추이·태스크 표."""
import streamlit as st

from dashboard import charts
from dashboard.common import colors, pct, require_result
from dashboard.style import STATUS

r = require_result()
base = r.run.base_date
cmap = colors(r)
pnames = {p.code: p.name for p in r.projects}

st.title("프로젝트 일정·진행 간트")
st.caption("프로젝트별 계획 일정과 실제 진행 상황을 한눈에 봅니다. "
           "**막대 색 = 상태** (🟢정상 · 🟡주의 · 🔴지연 · 🟠보류 · ⚪완료/예정, 프로젝트·태스크 공통) · "
           "**굵은 막대 + 회색 띠 = 프로젝트**, 그 아래 얇은 막대 = 태스크 · "
           "옅은 부분 = 계획 기간, 진한 부분 = 실제 진행도 · 세로선 = 기준일")

# --- 필터 (한 줄) ----------------------------------------------------------------
f1, f2, f3 = st.columns([3, 2, 1])
sel = f1.multiselect("프로젝트", list(pnames), default=list(pnames), format_func=lambda c: f"{c} {pnames[c]}")
flags = ["완료", "정상", "주의", "지연", "보류", "예정"]
sel_flags = f2.multiselect("태스크 상태", flags, default=flags, format_func=lambda f: f"{STATUS[f][1]} {f}")
show_tasks = f3.toggle("태스크 표시", value=True)

projects = [p for p in r.projects if p.code in sel]
tasks = [t for t in r.tasks if t.project_code in sel and t.flag in sel_flags]
if not projects:
    st.info("프로젝트를 하나 이상 선택하세요.")
    st.stop()
st.plotly_chart(charts.project_gantt(projects, tasks, cmap, base, show_tasks), theme=None,
                config={"displayModeBar": False})

# --- 프로젝트 상세 ---------------------------------------------------------------
st.divider()
code = st.selectbox("프로젝트 상세", [p.code for p in projects], format_func=lambda c: f"{c} {pnames[c]}")
p = next(x for x in r.projects if x.code == code)

m = st.columns(5)
m[0].metric("상태", f"{STATUS[p.flag][1]} {p.flag}", border=True)
m[1].metric("실적 진행도", pct(p.actual), f"{(p.actual - p.planned) * 100:+.1f}%p vs 계획", border=True)
m[2].metric("계획 진행도", pct(p.planned), f"기간 경과 {pct(p.time_elapsed, 0)}", delta_color="off", delta_arrow="off", border=True)
slip = "-" if p.slip_days is None else (f"{p.slip_days}일 늦음" if p.slip_days > 0 else f"{-p.slip_days}일 앞섬")
m[3].metric("일정 편차", slip, help="현재 실적에 계획상 도달했어야 하는 날짜와 기준일의 차이", border=True)
m[4].metric("SPI", "-" if p.spi is None else f"{p.spi:.2f}", help="실적 ÷ 계획 (1 미만 = 뒤처짐)", border=True)

left, right = st.columns([2, 3], gap="large")
with left:
    st.markdown("**주차별 진행 추이**")
    st.plotly_chart(charts.progress_trend(r.history, code, cmap[code]), theme=None,
                    config={"displayModeBar": False})
with right:
    st.markdown("**태스크 현황**")
    rows = [{"태스크": t.task_id, "태스크명": t.name, "담당": t.assignee, "상태": f"{STATUS[t.flag][1]} {t.flag}",
             "계획": t.planned * 100, "실적": t.actual * 100, "일정 편차(일)": t.slip_days,
             "출처": t.source_file or "엑셀 기준값", "충돌": "⚠" if t.conflicts else ""}
            for t in r.tasks if t.project_code == code]
    st.dataframe(rows, hide_index=True, column_config={
        "계획": st.column_config.ProgressColumn(format="%.0f%%", min_value=0, max_value=100, width="small"),
        "실적": st.column_config.ProgressColumn(format="%.0f%%", min_value=0, max_value=100, width="small"),
        "태스크명": st.column_config.TextColumn(width="medium")})

issues = [i for i in r.normalized.issues if i.project == code or code in i.text]   # PM 보고 + 코드 언급 개인 보고
if issues:
    with st.expander(f"보고서 이슈·리스크 {len(issues)}건", expanded=p.flag in ("지연", "주의")):
        for i in sorted(issues, key=lambda i: i.as_of, reverse=True):
            st.markdown(f"- **{i.as_of:%m/%d}** {i.author or ''}: {i.text}  \n  <small>{i.source_file}</small>",
                        unsafe_allow_html=True)
