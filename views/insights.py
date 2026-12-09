"""5. 페르소나 인사이트 — personas/*.md 마다 탭 하나: 요약 · 리스크 · 차주 액션 플랜."""
import json

import streamlit as st

from core.persona.engine import build_context, build_llm_prompt, use_llm
from core.persona.loader import FOCUS_KEYS, load_personas
from dashboard.common import app_config, regenerate_insight, require_result

SEVERITY = {"높음": ("▼", "red"), "중간": ("▲", "orange"), "낮음": ("●", "gray")}

r = require_result()
cfg = app_config()
personas, errors = load_personas(cfg.paths.personas)

st.title("페르소나 인사이트")
st.caption(f"기준일 {r.run.base_date} · 같은 분석 결과를 직무 관점별로 해석합니다. "
           f"`personas/` 폴더의 md 파일을 추가·삭제하면 탭이 바로 바뀝니다.")
for e in errors:
    st.warning(f"페르소나 로드 실패 — {e}", icon="⚠️")
if not personas:
    st.info("`personas/` 폴더에 페르소나 md 파일이 없습니다.")
    st.stop()

llm_ready = use_llm(cfg)
_r = cfg.llm.models.get("reasoning")
primary = f"{_r.provider}/{_r.name}" if _r else ""
by_id = {i.persona_id: i for i in r.insights}
tabs = st.tabs([f"{p.icon} {p.name}" for p in personas])

for persona, tab in zip(personas, tabs):
    with tab:
        ins = by_id.get(persona.id)
        head, btn = st.columns([4, 1.4], vertical_alignment="center")
        with head:
            chips = " ".join(f"`{f}`" for f in persona.focus)
            st.markdown(f"**관점 지표** {chips}" + (f" · **출력** {', '.join(persona.output)}" if persona.output else ""))
            if ins:
                model = ins.mode.removeprefix("llm:")
                fallback = ins.mode.startswith("llm") and model != primary
                how = (f"🟢 LLM `{model}`" + (" (대체 모델)" if fallback else "") if ins.mode.startswith("llm")
                       else "⚪ 규칙 템플릿")
                st.caption(f"{how}{' · 캐시 재사용' if ins.cached else ''} · 생성 {ins.generated_at:%m/%d %H:%M}"
                           + (" · ⚠️ 기준일이 현재 분석과 다름" if ins.base_date != r.run.base_date else ""))
        with btn:
            options = (["LLM", "규칙 템플릿"] if llm_ready else ["규칙 템플릿"])
            how_new = st.segmented_control("생성 방식", options, default=options[0], key=f"how_{persona.id}",
                                           label_visibility="collapsed")
            label = "재생성" if ins else "생성"
            if st.button(label, key=f"regen_{persona.id}", icon="🔄", width="stretch",
                         help="LLM은 캐시를 무시하고 판단 모델을 새로 호출합니다 (일일 한도 차감)"):
                with st.spinner(f"{persona.name} 인사이트 생성 중…"):
                    regenerate_insight(persona.id, force_rule=(how_new != "LLM"))
                st.rerun()

        if ins is None:
            st.info("아직 생성된 인사이트가 없습니다. 새로 추가된 페르소나라면 **생성** 버튼을 눌러 주세요.")
            continue
        if ins.note:
            st.warning(ins.note, icon="ℹ️")

        with st.container(border=True):
            st.markdown("##### 핵심 요약")
            for line in ins.summary:
                st.markdown(f"- {line}")

        left, right = st.columns(2, gap="large")
        with left:
            st.markdown(f"##### 리스크 ({len(ins.risks)})")
            for rk in ins.risks:
                icon, color = SEVERITY.get(rk.severity, ("●", "gray"))
                st.markdown(f":{color}[**{icon} {rk.severity}**] **{rk.target}**  \n{rk.detail}")
            if not ins.risks:
                st.caption("없음")
        with right:
            st.markdown(f"##### 차주 액션 플랜 ({len(ins.actions)})")
            for n, a in enumerate(ins.actions, 1):
                meta = " · ".join(x for x in (f"👤 {a.owner}" if a.owner else "", f"📅 {a.due}" if a.due else "") if x)
                st.markdown(f"**{n}.** {a.action}  \n:gray[{meta}]")
            if not ins.actions:
                st.caption("없음")

        with st.expander("페르소나 정의 (md 본문 = LLM 시스템 프롬프트)"):
            st.caption(f"파일: personas/{persona.file}")
            st.markdown(persona.body)
        with st.expander("LLM에 전달되는 분석 데이터"):
            st.caption("focus 지표에 해당하는 계산 결과만 JSON으로 요약해 전달합니다. "
                       + ", ".join(f"`{f}` {FOCUS_KEYS[f]}" for f in persona.focus))
            _, user_prompt = build_llm_prompt(persona, r)
            st.caption(f"입력 약 {len(user_prompt):,}자")
            st.json(json.loads(json.dumps(build_context(r, persona.focus), ensure_ascii=False, default=str)),
                    expanded=False)
