"""3. 인력 간트·포화도 — 포화도 알림 · 인원×월 히트맵 · 인력 단위 간트 · 직무별 가용 M/M."""
import streamlit as st

from dashboard import charts
from dashboard.common import colors, project_names, require_result
from dashboard.style import SAT_ICON

r = require_result()
base = r.run.base_date
base_m = f"{base:%Y-%m}"
cmap, pnames = colors(r), project_names(r)

st.title("인력 간트·포화도")
st.caption("월별 투입 합계 기준: < 0.75 M/M 여유 · 0.75~1.0 적정 · > 1.0 과부하 (config.yaml에서 조정)")

# --- 필터 (한 줄) ----------------------------------------------------------------
jobs = list(dict.fromkeys(e.job for e in r.hr.employees))
f1, f2 = st.columns([3, 2])
sel_jobs = f1.multiselect("직무", jobs, default=jobs)
span = f2.radio("표시 기간", ["전체 계획 기간", "기준월 이후"], horizontal=True)
employees = [e for e in r.hr.employees if e.job in sel_jobs]
months = sorted({l.month for l in r.loads})
if span == "기준월 이후":
    months = [m for m in months if m >= base_m]

# --- 포화도 알림: 당월 vs 향후 3개월 -------------------------------------------------
emp_ids = {e.emp_id for e in employees}
alerts = [a for a in r.alerts if a.emp_id in emp_ids]
now = [a for a in alerts if base_m in a.months]
later = [a for a in alerts if base_m not in a.months]
a1, a2 = st.columns(2)
with a1.container(border=True):
    st.markdown(f"**{base:%Y년 %m월} (기준월)**")
    for a in now:
        st.markdown(f"- {SAT_ICON[a.level]} **{a.level}** {a.name} ({a.job}) — {a.peak_mm:g} M/M"
                    + (f", {a.consecutive}개월 연속" if a.consecutive > 1 else ""))
    if not now:
        st.caption("과부하·여유 인원 없음")
with a2.container(border=True):
    st.markdown("**향후 3개월 예측** (투입계획 기준)")
    over = [a for a in later if a.level == "과부하"]
    under = [a for a in later if a.level == "여유"]
    for a in over:
        st.markdown(f"- 🔴 **과부하** {a.name} ({a.job}) — {', '.join(m[2:] for m in a.months)} 최대 {a.peak_mm:g}")
    if under:
        st.markdown(f"- 🔵 **여유 예상 {len(under)}명** — 투입계획 미확정 또는 프로젝트 종료 영향")
        st.caption(", ".join(f"{a.name}({a.months[0][2:]}~)" for a in under))
    if not later:
        st.caption("예측 구간 내 특이사항 없음")

# --- 히트맵 ----------------------------------------------------------------------
st.subheader("인원별 월간 투입 (M/M)")
if not employees:
    st.info("직무를 하나 이상 선택하세요.")
    st.stop()
st.plotly_chart(charts.saturation_heatmap(r.loads, employees, months, base_m, pnames), theme=None,
                config={"displayModeBar": False})

# --- 인력 단위 간트 ----------------------------------------------------------------
st.subheader("인력 단위 간트")
st.caption("인원마다 **첫 줄(회색 띠) = 월 합계 M/M** — 색으로 포화도 표시(🔴 빨강 ▲ = 1.0 초과 과부하, 진회색 = 적정, "
           "연회색 ▽ = 여유). 그 아래 └ 줄 = 프로젝트별 투입. 진한 세로선 = 월 경계, 가로선 = 인원 구분.")
default_people = [a.emp_id for a in now if a.emp_id in emp_ids] or [e.emp_id for e in employees[:5]]
names = {e.emp_id: f"{e.name} ({e.job})" for e in employees}
people = st.multiselect("인원 선택", list(names), default=default_people, format_func=names.get,
                        help="기본값: 기준월 과부하·여유 인원")
if people:
    sel_emp = [e for e in employees if e.emp_id in people]
    allocs = [a for a in r.hr.allocations if a.emp_id in people
              and (span == "전체 계획 기간" or a.month >= base_m)]
    st.plotly_chart(charts.people_gantt(allocs, sel_emp, cmap, pnames, base, r.loads), theme=None,
                    config={"displayModeBar": False})

# --- 직무별 가용 M/M --------------------------------------------------------------
st.subheader("직무별 가용 인력 (M/M)")
st.caption("가용 = Σ max(0, 1.0 − 개인 월 합계) · 초과 = Σ max(0, 개인 월 합계 − 1.0)")
cap_months = [m for m in sorted({c.month for c in r.capacity}) if m >= base_m][:4]
rows = []
for job in sel_jobs:
    row = {"직무": job}
    for m in cap_months:
        c = next(c for c in r.capacity if c.month == m and c.job == job)
        row[f"{m} 가용"] = c.available_mm
        row[f"{m} 초과"] = c.over_mm
    rows.append(row)
st.dataframe(rows, hide_index=True)
