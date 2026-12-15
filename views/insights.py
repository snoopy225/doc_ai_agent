"""5. 역할별 인사이트(페르소나) — personas/*.md 마다 탭 하나: 요약 · 리스크 · 차주 액션 플랜."""
import json

import streamlit as st

from core.persona.engine import build_context, build_llm_prompt, use_llm
from core.persona.loader import FOCUS_KEYS, load_personas
from dashboard.common import app_config, regenerate_insight, require_result

SEVERITY = {"높음": ("▼", "red"), "중간": ("▲", "orange"), "낮음": ("●", "gray")}
AI, BASIC = "AI 생성", "기본 요약"
FOCUS_LABEL = {"saturation": "인력 포화도", "allocation": "인력 재배치", "report_missing": "보고 제출",
               "schedule": "일정·지연", "issues": "이슈·요청", "conflicts": "보고 불일치",
               "delivery": "납기 리스크", "capacity": "가용 인력"}

r = require_result()
cfg = app_config()
personas, errors = load_personas(cfg.paths.personas)

st.title("역할별 인사이트")
st.caption(f"기준일 {r.run.base_date}")
st.markdown("같은 분석 결과(프로젝트 일정·인력 포화도·주간보고)를 **PM·HR·경영 등 역할의 눈으로 다시 정리**한 페이지입니다. "
            "아래 탭에서 **내 역할**을 고르면, 그 역할이 이번 주에 꼭 알아야 할 "
            "**① 핵심 요약 → ② 리스크 → ③ 다음 주 할 일**을 순서대로 보여 줍니다.")
for e in errors:
    st.warning(f"페르소나 로드 실패 — {e}", icon="⚠️")
if not personas:
    st.info("등록된 역할(페르소나)이 없습니다. 관리자에게 `personas/` 폴더 설정을 요청하세요.")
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
            chips = " · ".join(FOCUS_LABEL.get(f, f) for f in persona.focus)
            st.markdown(f"**이 역할이 주로 보는 지표** {chips}")
            if ins:
                model = ins.mode.removeprefix("llm:")
                fallback = ins.mode.startswith("llm") and model != primary
                how = (f"🟢 AI 생성 `{model}`" + (" (대체 모델)" if fallback else "") if ins.mode.startswith("llm")
                       else "⚪ 기본 요약 — AI 없이 정해진 기준(예: 포화도 1.0 초과, 일정 지연)으로 자동 작성")
                st.caption(f"{how}{' · 캐시 재사용' if ins.cached else ''} · 생성 {ins.generated_at:%m/%d %H:%M}"
                           + (" · ⚠️ 기준일이 현재 분석과 다름" if ins.base_date != r.run.base_date else ""))
        with btn:
            options = ([AI, BASIC] if llm_ready else [BASIC])
            how_new = st.segmented_control("생성 방식", options, default=options[0], key=f"how_{persona.id}",
                                           label_visibility="collapsed",
                                           help="AI 생성 = AI가 상황을 해석해 문장으로 작성 · "
                                                "기본 요약 = AI 없이 정해진 기준으로 빠르게 작성 (비용 0)")
            label = "재생성" if ins else "생성"
            if st.button(label, key=f"regen_{persona.id}", icon="🔄", width="stretch",
                         help="AI 생성은 저장된 결과를 무시하고 AI를 새로 호출합니다 (일일 사용 한도 차감)"):
                with st.spinner(f"{persona.name} 인사이트 생성 중…"):
                    regenerate_insight(persona.id, force_rule=(how_new != AI))
                st.rerun()

        if ins is None:
            st.info("아직 생성된 인사이트가 없습니다. 오른쪽 위 **생성** 버튼을 눌러 주세요.")
            continue
        if ins.note:
            st.warning(ins.note, icon="ℹ️")

        with st.container(border=True):
            st.markdown("##### ① 핵심 요약")
            st.caption("이 역할 관점에서 이번 주 가장 중요한 내용 3가지")
            for line in ins.summary:
                st.markdown(f"- {line}")

        left, right = st.columns(2, gap="large")
        with left:
            st.markdown(f"##### ② 리스크 ({len(ins.risks)})")
            st.caption("방치하면 문제가 될 수 있는 항목 · 심각도 ▼높음 ▲중간 ●낮음 · 굵은 글씨 = 대상(프로젝트·인원)")
            for rk in ins.risks:
                icon, color = SEVERITY.get(rk.severity, ("●", "gray"))
                st.markdown(f":{color}[**{icon} {rk.severity}**] **{rk.target}**  \n{rk.detail}")
            if not ins.risks:
                st.caption("없음")
        with right:
            st.markdown(f"##### ③ 다음 주 할 일 ({len(ins.actions)})")
            st.caption("위 리스크에 대응하기 위한 제안 · 👤 담당 · 📅 기한")
            for n, a in enumerate(ins.actions, 1):
                meta = " · ".join(x for x in (f"👤 {a.owner}" if a.owner else "", f"📅 {a.due}" if a.due else "") if x)
                st.markdown(f"**{n}.** {a.action}  \n:gray[{meta}]")
            if not ins.actions:
                st.caption("없음")

        st.markdown("")
        with st.expander("🔎 이 인사이트의 근거 데이터 보기"):
            st.caption("요약·리스크·할 일은 아래 계산 결과만을 근거로 작성됩니다. "
                       + " · ".join(f"**{FOCUS_LABEL.get(f, f)}**: {FOCUS_KEYS[f]}" for f in persona.focus))
            _, user_prompt = build_llm_prompt(persona, r)
            st.caption(f"입력 약 {len(user_prompt):,}자")
            st.json(json.loads(json.dumps(build_context(r, persona.focus), ensure_ascii=False, default=str)),
                    expanded=False)
        with st.expander("⚙️ 이 역할의 작성 지침 보기 (관리자용)"):
            st.caption(f"AI 생성 시 이 지침대로 쓰도록 지시합니다 · 파일: personas/{persona.file}")
            st.markdown(persona.body)

st.divider()
with st.expander("⚙️ 역할 추가·수정 방법 (관리자용)"):
    st.markdown("역할(페르소나)은 프로그램 폴더의 `personas/` 안에 있는 **설정 문서(.md) 한 개 = 탭 한 개**입니다.  \n"
                "- 새 역할 추가: 기존 문서(예: `PM.md`)를 복사해 이름·주로 보는 지표·작성 지침을 고친 뒤 저장\n"
                "- 역할 삭제: 해당 문서를 삭제\n"
                "- 저장 후 이 페이지를 새로고침하면 탭이 바로 반영됩니다 (코드 수정 불필요).")
