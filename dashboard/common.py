"""Streamlit 공통: 결과 로딩(캐시) · 사이드바(기준일/모드/파이프라인 실행) · 공용 헬퍼."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import streamlit as st

from core.config import load_config
from core.pipeline import RESULT_FILE, PipelineResult, load_result, run
from dashboard.style import project_colors

MODES = {"config": "config.yaml 설정 따름", "rule_only": "규칙기반만 (토큰 0)", "hybrid": "hybrid (저신뢰 문서만 LLM)",
         "llm_only": "LLM 전체"}


@st.cache_data(show_spinner=False)
def _load(path: str, mtime: float) -> PipelineResult | None:      # mtime이 바뀌면 캐시 무효화
    return load_result(Path(path).parent)


def get_result() -> PipelineResult | None:
    path = load_config().paths.processed / RESULT_FILE
    if not path.exists():
        return None
    return _load(str(path), path.stat().st_mtime)


def run_pipeline(base: date, mode: str) -> None:
    cfg = load_config()
    if mode != "config":
        cfg.llm.mode = mode
    with st.spinner("문서 수집 → 파싱 → 정규화 → 지표 계산 중…"):
        run(cfg, base)
    st.cache_data.clear()
    st.toast("파이프라인 실행 완료", icon="✅")


def sidebar(result: PipelineResult | None) -> None:
    cfg = load_config()
    with st.sidebar:
        st.markdown("### ⚙️ 분석 실행")
        default_base = result.run.base_date if result else cfg.base_date
        base = st.date_input("기준일", value=default_base, help="진행도(일정 경과)와 포화도 기준월을 정하는 날짜")
        mode = st.selectbox("처리 모드", list(MODES), format_func=MODES.get, index=0)
        if st.button("파이프라인 실행", type="primary", width="stretch"):
            run_pipeline(base, mode)
            st.rerun()

        if result is None:
            st.info("분석 결과가 없습니다. 위 버튼으로 파이프라인을 실행하세요.")
            return
        r = result.run
        st.divider()
        st.markdown("### 📄 데이터 현황")
        st.caption(f"기준일 **{r.base_date}** · 생성 {r.generated_at:%m/%d %H:%M}")
        st.caption(f"HR 엑셀: {r.hr_file}")
        parsers = ", ".join(f"{k} {v}" for k, v in r.parser_counts.items())
        st.caption(f"보고서 {r.report_files}개 ({parsers})")
        llm_on = any("사용 가능" in v for v in r.llm_roles.values()) and r.llm_mode != "rule_only"
        st.caption(f"처리 모드: {'🟢 LLM ' + r.llm_mode if llm_on else '⚪ 규칙기반'}")
        for role, s in r.llm_roles.items():
            st.caption(f"· {'파싱' if role == 'parsing' else '판단'}: {s}")


def colors(result: PipelineResult) -> dict[str, str]:
    return project_colors([p.code for p in result.hr.projects])


def project_names(result: PipelineResult) -> dict[str, str]:
    return {p.code: p.name for p in result.hr.projects}


def require_result() -> PipelineResult:
    result = get_result()
    if result is None:
        st.warning("분석 결과가 없습니다. 왼쪽 사이드바에서 **파이프라인 실행**을 눌러 주세요.")
        st.stop()
    return result


def pct(x: float | None, digits: int = 1) -> str:
    return "-" if x is None else f"{x * 100:.{digits}f}%"
