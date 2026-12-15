"""Streamlit 공통: 결과 로딩(캐시) · 사이드바(기준일/모드/파이프라인 실행) · 공용 헬퍼."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import streamlit as st

from core.config import ROLE_LABEL, AppConfig, load_config
from core.ingest.excel_loader import find_latest_excel
from core.ingest.report_loader import SUPPORTED
from core.llm.client import usage_report
from core.persona.engine import generate_insight, rule_insight
from core.persona.loader import load_personas
from core.pipeline import RESULT_FILE, PipelineResult, load_result, run, save_result
from dashboard.style import project_colors

MODES = {"rule_only": "규칙기반", "hybrid": "hybrid", "llm_only": "LLM만"}


def mode_options(default_mode: str) -> tuple[list[str], dict[str, str]]:
    """처리 모드 선택지: 맨 앞 'default(설정된 모드)' + config와 다른 모드들."""
    labels = {"config": f"default({MODES.get(default_mode, default_mode)})"}
    labels.update({k: v for k, v in MODES.items() if k != default_mode})
    return list(labels), labels


def app_config() -> AppConfig:
    """config.yaml + 이 브라우저 세션의 사이드바 설정(LLM 사용·처리 모드)을 덮어쓴 설정."""
    cfg = load_config()
    ss = st.session_state
    if "llm_enabled" in ss:
        cfg.llm.enabled = bool(ss["llm_enabled"])
    mode = ss.get("llm_mode", "config")
    if mode != "config":
        cfg.llm.mode = mode
    return cfg


def stale_inputs(result: PipelineResult) -> list[str]:
    """분석 결과 생성 이후 바뀐 입력 파일 설명 (없으면 빈 목록)."""
    cfg = load_config()
    gen = result.run.generated_at.timestamp()
    out = []
    try:
        hr = find_latest_excel(cfg.paths.hr_excel)
        if hr.name != result.run.hr_file or hr.stat().st_mtime > gen:
            out.append(f"HR 엑셀 변경({hr.name})")
    except FileNotFoundError:
        out.append("HR 엑셀 없음")
    folder = cfg.paths.reports
    files = ({p.name: p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED}
             if folder.exists() else {})
    done = {r.source_file for r in result.reports}
    added = files.keys() - done
    removed = done - files.keys()
    changed = [n for n in files.keys() & done if files[n].stat().st_mtime > gen]
    if added:
        out.append(f"보고서 추가 {len(added)}개")
    if removed:
        out.append(f"보고서 삭제 {len(removed)}개")
    if changed:
        out.append(f"보고서 수정 {len(changed)}개")
    return out


@st.cache_data(show_spinner=False)
def _load(path: str, mtime: float) -> PipelineResult | None:      # mtime이 바뀌면 캐시 무효화
    return load_result(Path(path).parent)


def get_result() -> PipelineResult | None:
    path = load_config().paths.processed / RESULT_FILE
    if not path.exists():
        return None
    return _load(str(path), path.stat().st_mtime)


def run_pipeline(base: date | None = None) -> None:
    """사이드바 설정(기준일·LLM 사용·처리 모드)으로 파이프라인 실행."""
    cfg = app_config()
    base = base or st.session_state.get("base_date") or cfg.base_date
    with st.spinner("문서 수집 → 파싱 → 정규화 → 지표 계산 → 페르소나 인사이트 생성 중…"):
        run(cfg, base)
    st.cache_data.clear()
    st.toast("파이프라인 실행 완료", icon="✅")


def regenerate_insight(persona_id: str, force_rule: bool = False) -> None:
    """페르소나 하나만 다시 생성해 결과 파일에 반영 (LLM은 캐시 무시)."""
    cfg = app_config()
    result = load_result(cfg.paths.processed)
    if result is None:
        return
    personas, _ = load_personas(cfg.paths.personas)
    persona = next((p for p in personas if p.id == persona_id), None)
    if persona is None:
        st.error(f"페르소나 '{persona_id}' md 파일을 찾을 수 없습니다.")
        return
    if force_rule:
        ins = rule_insight(persona, result)
    else:
        ins = generate_insight(persona, result, cfg, refresh=True)
    result.insights = [i for i in result.insights if i.persona_id != persona_id] + [ins]
    save_result(result, cfg.paths.processed)
    st.cache_data.clear()
    if ins.note:
        st.toast(ins.note[:120], icon="⚠️")
    else:
        st.toast(f"{persona.name} 인사이트 생성 완료 ({ins.mode})", icon="✅")


def _usage_panel() -> None:
    cfg = app_config()
    st.markdown("### 🤖 LLM 사용량 (오늘)")
    if not cfg.llm.enabled or cfg.llm.mode == "rule_only":
        st.caption("LLM 꺼짐 — 규칙기반만 사용 (토큰 0)")
    for row in usage_report(cfg):
        role = ROLE_LABEL.get(row["role"], row["role"])
        avail = cfg.llm.role_available(row["role"])
        used, rpd = row["requests"], row["rpd"]
        label = f"{role} · {row['model'].split('/', 1)[1]}" + ("" if avail else " (키 없음/꺼짐)")
        if rpd:
            st.progress(min(1.0, used / rpd), text=f"{label}: {used}/{rpd}회")
        else:
            st.caption(f"{label}: {used}회 (한도 없음)")
        extra = []
        if rpd and used >= rpd:
            extra.append("한도 소진 → 대체 모델/규칙 사용")
        if row["cache_hits"]:
            extra.append(f"캐시 {row['cache_hits']}")
        if row["errors"]:
            extra.append(f"오류 {row['errors']}")
        if row["input_tokens"] or row["output_tokens"]:
            extra.append(f"토큰 {row['input_tokens'] + row['output_tokens']:,}")
        if extra:
            st.caption(" · ".join(extra))


def sidebar(result: PipelineResult | None) -> None:
    cfg = load_config()
    with st.sidebar:
        st.markdown("### ⚙️ 분석 실행")
        default_base = result.run.base_date if result else cfg.base_date
        st.date_input("기준일", value=default_base, key="base_date",
                      help="진행도(일정 경과)와 포화도 기준월을 정하는 날짜")
        llm_on = st.toggle("LLM 사용", value=cfg.llm.enabled, key="llm_enabled",
                           help="끄면 규칙기반만으로 파싱·인사이트 생성 (토큰 0). 이 브라우저 세션에만 적용되며, "
                                "'데이터 업로드' 페이지에서 config.yaml에 저장할 수 있습니다.")
        options, labels = mode_options(cfg.llm.mode)
        st.selectbox("처리 모드", options, format_func=labels.get, index=0, key="llm_mode", disabled=not llm_on,
                     help="default = config.yaml의 llm.mode · 규칙기반 = LLM 없이(토큰 0) · "
                          "hybrid = 규칙 파서의 추출 품질이 낮은 문서만 LLM · LLM만 = 모든 문서를 LLM으로")
        if st.button("파이프라인 실행", type="primary", width="stretch"):
            run_pipeline()
            st.rerun()

        if result is None:
            st.info("분석 결과가 없습니다. 위 버튼으로 파이프라인을 실행하세요.")
            return
        stale = stale_inputs(result)
        if stale:
            st.warning("분석 이후 입력이 바뀌었습니다: " + ", ".join(stale) + " → 파이프라인을 다시 실행하세요.",
                       icon="🔄")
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
            st.caption(f"· {ROLE_LABEL.get(role, role)}: {s}")
        st.divider()
        _usage_panel()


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
