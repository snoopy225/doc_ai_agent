"""1. 개요 — KPI · 프로젝트 진행도(계획 vs 실적) · 주요 알림."""
import streamlit as st

from dashboard import charts
from dashboard.common import pct, require_result
from dashboard.style import SAT_ICON, STATUS

r = require_result()
k = r.kpi
base = r.run.base_date

st.title("HR·프로젝트 통합 현황")
st.caption(f"기준일 {base} · 주간보고·HR 엑셀 자동 분석 결과")

# --- KPI ----------------------------------------------------------------------
c = st.columns(5)
c[0].metric("진행 중 프로젝트", f"{k.projects_active}개", f"완료 {k.projects_done}개", delta_color="off", delta_arrow="off",
            border=True)
c[1].metric("지연 프로젝트", f"{k.projects_delayed}개", f"주의 {k.projects_warn}개", delta_color="off", delta_arrow="off",
            border=True, help="계획 대비 실적이 20%p 이상 뒤처지면 지연, 10%p 이상이면 주의")
gap = (k.avg_actual - k.avg_planned) * 100
c[2].metric("평균 실적 진행도", pct(k.avg_actual), f"{gap:+.1f}%p (계획 {pct(k.avg_planned)})",
            border=True, help="진행 중 프로젝트 평균. 음수면 계획보다 뒤처짐")
c[3].metric(f"과부하 인원 ({base:%m}월)", f"{k.people_over}명", f"여유 {k.people_under}명", delta_color="off", delta_arrow="off",
            border=True, help="월 투입 합계 > 1.0 M/M 과부하, < 0.75 M/M 여유")
rate = "-" if k.submission_rate is None else f"{k.submission_rate:.0%}"
c[4].metric("주간보고 제출률", rate, f"{k.submission_week:%m/%d} 주" if k.submission_week else None,
            delta_color="off", delta_arrow="off", border=True)

# --- 프로젝트 진행도 ------------------------------------------------------------
left, right = st.columns([3, 2], gap="large")
with left:
    st.subheader("프로젝트 진행도")
    st.caption("막대 = 보고서 기반 실적, 검은 눈금 = 오늘까지 계획상 도달했어야 할 진행도")
    st.plotly_chart(charts.progress_bullet(r.projects), theme=None, config={"displayModeBar": False})
    with st.expander("표로 보기"):
        st.dataframe(
            [{"코드": p.code, "프로젝트": p.name, "PM": p.pm, "상태": f"{STATUS[p.flag][1]} {p.flag}",
              "계획": p.planned * 100, "실적": p.actual * 100, "차이(%p)": round(p.gap * 100, 1),
              "일정 편차(일)": p.slip_days, "SPI": p.spi, "지연·보류": f"{p.n_delayed}/{p.n_tasks}"}
             for p in r.projects],
            hide_index=True,
            column_config={"계획": st.column_config.ProgressColumn(format="%.0f%%", min_value=0, max_value=100),
                           "실적": st.column_config.ProgressColumn(format="%.0f%%", min_value=0, max_value=100)})

# --- 주요 알림 -------------------------------------------------------------------
with right:
    st.subheader("주요 알림")
    delayed = sorted((t for t in r.tasks if t.flag in ("지연", "보류")), key=lambda t: -t.gap)
    with st.container(border=True):
        st.markdown(f"**{STATUS['지연'][1]} 지연·보류 태스크 {len(delayed)}건**")
        for t in delayed[:5]:
            slip = "미착수" if t.slip_days is None else f"{t.slip_days}일 늦음"
            st.markdown(f"- `{t.task_id}` {t.name} — {t.assignee} · 실적 {t.actual:.0%} / 계획 {t.planned:.0%} "
                        f"({slip}) **{STATUS[t.flag][1]} {t.flag}**")
        if len(delayed) > 5:
            st.caption(f"외 {len(delayed) - 5}건 → '프로젝트 일정·진행 간트'에서 확인")
        if not delayed:
            st.caption("없음")

    base_m = f"{base:%Y-%m}"
    now = [a for a in r.alerts if base_m in a.months]
    with st.container(border=True):
        st.markdown(f"**👥 {base:%m}월 인력 포화도**")
        for a in now:
            st.markdown(f"- {SAT_ICON[a.level]} **{a.level}** {a.name} ({a.job}) — "
                        f"{a.peak_mm:g} M/M" + (f", {a.consecutive}개월 연속" if a.consecutive > 1 else ""))
        if not now:
            st.caption("과부하·여유 인원 없음")

    missing = [s for s in r.normalized.submissions if s.source_file is None]
    conflicts = [t for t in r.normalized.tasks.values() if t.conflicts]
    with st.container(border=True):
        st.markdown("**📄 보고 현황**")
        st.markdown(f"- 미제출 {len(missing)}건" + (": " + ", ".join(f"{s.who}({s.week_end:%m/%d} 주)"
                                                                 for s in missing) if missing else ""))
        st.markdown(f"- 개인/PM 보고 값 충돌 {len(conflicts)}건"
                    + (": " + ", ".join(f"`{t.task_id}`" for t in conflicts) if conflicts else ""))
        st.markdown(f"- 저신뢰 문서 {k.low_confidence_docs}건 · 매칭 실패 항목 {k.unmatched}건")
