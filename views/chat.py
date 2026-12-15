"""0. AI 어시스턴트 — 분석 결과에 대해 자연어로 질문하면 답변 + 차트·표로 응답."""
import streamlit as st

from core.chat.agent import HELP_TEXT, Memory, Turn, answer, make_ctx
from core.llm.client import get_client
from core.persona.loader import load_personas
from dashboard.chat_render import render_reply
from dashboard.common import app_config, require_result

EXAMPLES = ["전체 현황 어때?", "P03 상황 요약해줘", "상담 플랫폼 간트차트 보여줘", "P03 인원은 어떻게 배정돼 있어?",
            "12월 과부하 인원은?", "이서연 이번 달 투입 현황", "지연된 태스크 뭐 있어?", "이번 주 보고 안 낸 사람 있어?",
            "최지우 최근 주간보고 요약해줘", "HR 관점에서 재배치 제안해줘"]

r = require_result()
cfg = app_config()
personas, _ = load_personas(cfg.paths.personas)
ctx = make_ctx(r, personas, cfg.paths.reports)
client = get_client(cfg, "chat")
ss = st.session_state
ss.setdefault("chat", [])               # [{"role": "user"|"assistant", "text": str, "reply": ChatReply|None}]
ss.setdefault("chat_mem", Memory())


def _scroll_to_bottom() -> None:
    """새 질문·답변이 화면 아래에 생기면 자동으로 따라 내려간다 (st.html은 iframe 없이 본문에서 실행)."""
    ss["_scroll_n"] = ss.get("_scroll_n", 0) + 1          # 매번 다른 내용 → 스크립트 재실행 보장
    st.html(f"""<script>/* {ss['_scroll_n']} */
    (function () {{
      const go = () => {{
        for (const sel of ['[data-testid="stMain"]', '[data-testid="stAppScrollToBottomContainer"]', 'section.main']) {{
          const el = document.querySelector(sel);
          if (el) el.scrollTo({{top: el.scrollHeight, behavior: "smooth"}});
        }}
        window.scrollTo({{top: document.body.scrollHeight, behavior: "smooth"}});
      }};
      go(); setTimeout(go, 150); setTimeout(go, 600);   // 차트가 늦게 그려져 높이가 늘어나는 경우 대비
    }})();
    </script>""", unsafe_allow_javascript=True, width="content")


def _pick() -> None:
    ss.pending_q = ss.example_q
    ss.example_q = None


head, btn = st.columns([5, 1], vertical_alignment="bottom")
with head:
    st.title("AI 어시스턴트")
    spec = cfg.llm.models.get("chat")
    mode = (f"🟢 LLM `{spec.name}`이 질문을 해석하고 답변합니다" if client and spec
            else "⚪ 규칙 응답 — LLM이 꺼져 있거나 키가 없어 키워드로 질문을 해석하고 템플릿으로 답합니다 (토큰 0)")
    st.caption(f"기준일 {r.run.base_date} 분석 결과 기준 · {mode}")
with btn:
    if st.button("대화 지우기", icon="🧹", width="stretch", disabled=not ss.chat):
        ss.chat, ss.chat_mem = [], Memory()
        st.rerun()

question = st.chat_input("프로젝트·인력·보고서에 대해 물어보세요 (예: P03 인원은 어떻게 배정돼 있어?)")
question = question or ss.pop("pending_q", None)

if not ss.chat and not question:
    with st.chat_message("assistant"):
        st.markdown(HELP_TEXT)
st.pills("예시 질문", EXAMPLES, key="example_q", on_change=_pick, label_visibility="collapsed")

for n, m in enumerate(ss.chat):
    with st.chat_message(m["role"]):
        if m["role"] == "user":
            st.markdown(m["text"])
        else:
            render_reply(m["reply"], r, key=f"m{n}")

if question:
    history = [Turn(ss.chat[i]["text"], ss.chat[i + 1]["text"])
               for i in range(0, len(ss.chat) - 1, 2) if ss.chat[i]["role"] == "user"]
    with st.chat_message("user"):
        st.markdown(question)
    _scroll_to_bottom()
    with st.chat_message("assistant"):
        with st.spinner("분석 결과를 조회하는 중…"):
            reply = answer(question, ctx, cfg, history, ss.chat_mem, client=client, use_llm=client is not None)
        render_reply(reply, r, key=f"m{len(ss.chat) + 1}")
    ss.chat += [{"role": "user", "text": question, "reply": None},
                {"role": "assistant", "text": reply.text, "reply": reply}]
    _scroll_to_bottom()
