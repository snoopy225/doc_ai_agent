"""4. 보고서 분석 — 문서별 원문 ↔ 추출 결과 · 파서/추출 품질 · 보고 제출 현황 · 매칭 실패/충돌 · 이슈."""
from collections import Counter
from pathlib import Path

import pandas as pd
import streamlit as st

from core.config import load_config
from core.ingest.report_loader import load_report
from core.models import ParsedReport, ReportType
from core.parse.matcher import Matcher
from core.parse.rule_parser import parse_report
from dashboard.common import project_names, require_result

TYPE_LABEL = {ReportType.PERSONAL_WEEKLY: "개인 주간", ReportType.PERSONAL_DAILY: "개인 일일",
              ReportType.PM_WEEKLY: "PM 주간"}
PCT = st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1)

r = require_result()
cfg = load_config()
thr = cfg.llm.hybrid_confidence_threshold
pnames = project_names(r)
tasks = {t.task_id: t for t in r.hr.tasks}


def parser_label(parser: str, short: bool = False) -> str:
    if not parser.startswith("llm"):
        return "⚪ 규칙"
    return "🟢 LLM" if short else f"🟢 LLM ({parser.removeprefix('llm:').split('/', 1)[-1]})"


def who(rep: ParsedReport) -> str:
    if rep.report_type == ReportType.PM_WEEKLY:
        return f"{rep.project} {pnames.get(rep.project, '')}".strip() if rep.project else "-"
    return rep.author or "-"


@st.cache_data(show_spinner=False)
def raw_text(path: str, mtime: float) -> str:
    return load_report(path).text


@st.cache_data(show_spinner=False)
def rule_parse(path: str, mtime: float, _hr, generated: str) -> ParsedReport:
    """LLM으로 처리된 문서를 규칙 파서로 다시 읽어 비교용으로 반환 (토큰 0)."""
    return parse_report(load_report(path), Matcher(_hr))


def items_frame(rep: ParsedReport) -> pd.DataFrame:
    return pd.DataFrame([{
        "프로젝트": it.project or "?", "태스크": it.task or "매칭 실패",
        "WBS 태스크명": tasks[it.task].name if it.task in tasks else "",
        "보고서 표현": it.task_text, "진척률": it.progress,
        "상태": it.status.value if it.status else "", "추출 품질": it.confidence,
        "차주 계획": it.next_plan or ""} for it in rep.items])


def item_diff(rule: ParsedReport, llm: ParsedReport) -> list[dict]:
    """태스크별 규칙 vs LLM 추출 비교 (매칭 실패 항목은 원문 표현으로 구분)."""
    def key(it):
        return it.task or f"?{it.task_text}"
    by_rule, by_llm = {key(i): i for i in rule.items}, {key(i): i for i in llm.items}
    rows = []
    for k in dict.fromkeys([*by_rule, *by_llm]):
        a, b = by_rule.get(k), by_llm.get(k)
        if a is None:
            note = "LLM만 추출"
        elif b is None:
            note = "규칙만 추출"
        else:
            note = "일치" if a.progress == b.progress else "진척률 다름"
        rows.append({"태스크": "매칭 실패" if k.startswith("?") else k, "보고서 표현": (b or a).task_text,
                     "규칙": a.progress if a else None, "LLM": b.progress if b else None, "비교": note})
    return rows


# -----------------------------------------------------------------------------
st.title("보고서 분석")
st.caption(f"기준일 {r.run.base_date} · 주간·일일·PM 보고서에서 추출한 내용과 원문을 비교합니다. "
           f"hybrid 모드는 규칙 파서의 추출 품질이 {thr:.0%} 미만인 문서만 AI(LLM)로 다시 읽습니다.")
st.info("**추출 품질**은 작성자나 보고 내용을 평가하는 점수가 아닙니다. 시스템이 문서 형식(표·문장)을 얼마나 "
        "정확히 읽어냈는지 스스로 추정한 값으로, 낮으면 *시스템이 잘못 읽었을 수 있으니 원문을 한 번 확인하라*는 뜻입니다.",
        icon="ℹ️")

n_llm = sum(rep.parser.startswith("llm") for rep in r.reports)
ext = Counter(Path(rep.source_file).suffix.lower() for rep in r.reports)
missing = [s for s in r.normalized.submissions if s.source_file is None]
low = [rep for rep in r.reports if rep.confidence < thr]
c = st.columns(5)
c[0].metric("보고서", f"{len(r.reports)}개", " · ".join(f"{k[1:].upper()} {v}" for k, v in sorted(ext.items())),
            delta_color="off", delta_arrow="off", border=True)
c[1].metric("LLM 처리 문서", f"{n_llm}개", f"규칙 {len(r.reports) - n_llm}개", delta_color="off", delta_arrow="off",
            border=True, help="규칙 파서 추출 품질이 낮아 LLM으로 다시 읽은 문서 (LLM이 꺼져 있으면 0)")
c[2].metric("원문 확인 권장 문서", f"{len(low)}개", f"기준 {thr:.0%} 미만", delta_color="off", delta_arrow="off",
            border=True, help="AI 재처리 후에도 시스템이 확실히 읽지 못한 문서 → 원문 확인 권장")
c[3].metric("매칭 실패 항목", f"{len(r.normalized.unmatched)}건", f"보고 충돌 {r.kpi.conflicts}건",
            delta_color="off", delta_arrow="off", border=True, help="WBS 태스크와 연결하지 못했거나 진척률을 못 읽은 항목")
c[4].metric("주간보고 미제출", f"{len(missing)}건", f"최근 주 제출률 {r.kpi.submission_rate:.0%}"
            if r.kpi.submission_rate is not None else None, delta_color="off", delta_arrow="off", border=True)

tab_doc, tab_sub, tab_bad, tab_issue = st.tabs(["📄 문서별 추출 결과", "🗓️ 보고 제출 현황", "⚠️ 매칭 실패·충돌",
                                                 f"💬 이슈·요청 ({len(r.normalized.issues)})"])

# --- 1. 문서별 ----------------------------------------------------------------------
with tab_doc:
    f1, f2, f3 = st.columns([2, 1.3, 1], vertical_alignment="bottom")
    types = f1.multiselect("보고서 유형", list(TYPE_LABEL), default=list(TYPE_LABEL), format_func=TYPE_LABEL.get)
    which = f2.segmented_control("파서", ["전체", "규칙", "LLM"], default="전체")
    only_low = f3.toggle("확인 권장만", help=f"추출 품질 {thr:.0%} 미만 문서만")
    docs = [rep for rep in r.reports if rep.report_type in types
            and (which in (None, "전체") or (which == "LLM") == rep.parser.startswith("llm"))
            and (not only_low or rep.confidence < thr)]
    docs.sort(key=lambda d: (-d.period.end.toordinal(), d.report_type.value, d.source_file))

    if not docs:
        st.info("조건에 맞는 보고서가 없습니다.")
    else:
        st.dataframe(
            [{"파일": d.source_file, "유형": TYPE_LABEL[d.report_type], "작성자·프로젝트": who(d),
              "기간": f"{d.period.start:%m/%d}~{d.period.end:%m/%d}", "파서": parser_label(d.parser, short=True),
              "추출 품질": d.confidence, "항목": len(d.items), "이슈·요청": len(d.issues) + len(d.requests)}
             for d in docs],
            hide_index=True, height=min(38 + 35 * len(docs), 300),
            column_config={"추출 품질": PCT, "파일": st.column_config.TextColumn(width="medium")})

        doc = st.selectbox("자세히 볼 문서", docs, format_func=lambda d: f"{d.source_file} · {parser_label(d.parser)}")
        path = cfg.paths.reports / doc.source_file

        left, right = st.columns(2, gap="large")
        with left:
            st.markdown("##### 원문")
            if path.exists():
                kind = "PDF에서 추출한 텍스트" if path.suffix.lower() == ".pdf" else "텍스트 파일"
                st.caption(f"{kind} · {path.stat().st_size / 1024:.1f} KB")
                st.code(raw_text(str(path), path.stat().st_mtime), language=None, wrap_lines=True, height=560)
            else:
                st.warning("원본 파일이 보고서 폴더에 없습니다 (분석 이후 삭제됨).")
        with right:
            st.markdown("##### 추출 결과")
            meta = [TYPE_LABEL[doc.report_type], f"작성자 **{doc.author or '-'}**"]
            if doc.project:
                meta.append(f"프로젝트 **{doc.project}** {pnames.get(doc.project, '')}")
            meta += [f"기간 {doc.period.start}~{doc.period.end}", parser_label(doc.parser),
                     f"추출 품질 **{doc.confidence:.0%}**"]
            st.markdown(" · ".join(meta))
            if doc.items:
                st.dataframe(items_frame(doc), hide_index=True, column_config={"진척률": PCT, "추출 품질": PCT})
            else:
                st.caption("추출된 태스크 항목 없음")
            for label, lines in (("이슈", doc.issues), ("요청", doc.requests)):
                if lines:
                    st.markdown(f"**{label}**  \n" + "\n".join(f"- {x}" for x in lines))
            if doc.summary:
                st.markdown(f"**총평** {doc.summary}")

        if doc.parser.startswith("llm") and path.exists():
            rule = rule_parse(str(path), path.stat().st_mtime, r.hr, str(r.run.generated_at))
            with st.expander(f"규칙 파서 결과와 비교 — 규칙 추출 품질 {rule.confidence:.0%} → LLM {doc.confidence:.0%}",
                             expanded=True):
                st.caption("규칙 파서가 자유서술을 충분히 읽지 못해(추출 품질 미달) LLM으로 다시 처리한 문서입니다.")
                st.dataframe([
                    {"항목": "작성자", "규칙": rule.author or "-", "LLM": doc.author or "-"},
                    {"항목": "기간", "규칙": f"{rule.period.start}~{rule.period.end}",
                     "LLM": f"{doc.period.start}~{doc.period.end}"},
                    {"항목": "태스크 항목 수", "규칙": str(len(rule.items)), "LLM": str(len(doc.items))},
                    {"항목": "이슈·요청 수", "규칙": str(len(rule.issues) + len(rule.requests)),
                     "LLM": str(len(doc.issues) + len(doc.requests))},
                    {"항목": "문서 추출 품질", "규칙": f"{rule.confidence:.0%}", "LLM": f"{doc.confidence:.0%}"},
                ], hide_index=True)
                rows = item_diff(rule, doc)
                if rows:
                    st.dataframe(rows, hide_index=True, column_config={"규칙": PCT, "LLM": PCT})
                else:
                    st.caption("두 파서 모두 WBS 태스크 항목이 없다고 판단했습니다 (담당 태스크 없이 지원 업무만 적은 보고 → "
                               "진행도 계산에서 제외). LLM은 문서 해석을 확인해 추출 품질을 높였습니다.")
        elif not doc.parser.startswith("llm"):
            st.caption(f"⚪ 규칙 파서 추출 품질이 기준({thr:.0%}) 이상이라 LLM 호출 없이 규칙 결과를 사용했습니다 (토큰 0).")

# --- 2. 제출 현황 ---------------------------------------------------------------------
with tab_sub:
    subs = r.normalized.submissions
    if not subs:
        st.info("주간보고가 없습니다.")
    else:
        weeks = sorted({(s.week_start, s.week_end) for s in subs})
        wlabel = {w: f"{w[0]:%m/%d}~{w[1]:%m/%d}" for w in weeks}
        grid: dict[tuple[str, str], dict[str, str]] = {}
        for s in subs:
            kind = "개인 주간" if s.kind == "personal_weekly" else "PM 주간"
            name = s.who if s.kind == "personal_weekly" else f"{s.who} {pnames.get(s.who, '')}"
            grid.setdefault((kind, name), {})[wlabel[(s.week_start, s.week_end)]] = (
                "❌ 미제출" if s.source_file is None else ("✅" if s.expected else "✅ 대상 외"))
        frame = pd.DataFrame([{"구분": k, "작성자·프로젝트": n, **{wlabel[w]: cells.get(wlabel[w], "") for w in weeks}}
                              for (k, n), cells in grid.items()])
        src = ("HR 엑셀 '보고대상' 시트" if r.hr.report_targets is not None
               else "투입 기준(그 달 M/M > 0 인원, 진행 기간 프로젝트) — HR 엑셀에 '보고대상' 시트가 없음")
        st.caption(f"주차별 제출 대상: {src}. 빈 칸 = 그 주 대상 아님. 일일보고는 주간보고 제출로 치지 않습니다.")
        st.dataframe(frame, hide_index=True)

        rate_cols = st.columns(len(weeks))
        for col, w in zip(rate_cols, weeks):
            ws = [s for s in subs if (s.week_start, s.week_end) == w and s.expected]
            done = sum(s.source_file is not None for s in ws)
            col.metric(f"{wlabel[w]} 주", f"{done / len(ws):.0%}" if ws else "-", f"{done}/{len(ws)}건",
                       delta_color="off", delta_arrow="off")
        if missing:
            st.markdown("**미제출 목록**")
            for s in missing:
                name = s.who if s.kind == "personal_weekly" else f"{s.who} PM 보고"
                st.markdown(f"- ❌ {name} — {s.week_start:%m/%d}~{s.week_end:%m/%d} 주")
        daily = Counter(rep.author for rep in r.reports if rep.report_type == ReportType.PERSONAL_DAILY)
        if daily:
            st.caption("일일보고: " + ", ".join(f"{a} {n}건" for a, n in sorted(daily.items())))

# --- 3. 매칭 실패·충돌 ------------------------------------------------------------------
with tab_bad:
    st.markdown(f"##### 매칭 실패 항목 ({len(r.normalized.unmatched)})")
    st.caption("보고서 문장을 WBS 태스크와 연결하지 못했거나 진척률을 읽지 못한 항목입니다. 진행도 계산에서 빠집니다.")
    if r.normalized.unmatched:
        st.dataframe([{"파일": u.source_file, "보고서 표현": u.task_text, "사유": u.reason}
                      for u in r.normalized.unmatched], hide_index=True)
    else:
        st.caption("없음")

    conflicts = [t for t in r.normalized.tasks.values() if t.conflicts]
    st.markdown(f"##### 개인·PM 보고 충돌 ({len(conflicts)})")
    rule = {"personal": "개인 보고 우선", "pm": "PM 보고 우선", "latest": "추출 품질 높은 쪽"}[cfg.progress.report_priority]
    st.caption(f"같은 날짜 보고끼리 진척률이 5%p 이상 다른 태스크입니다. 채택 규칙: **{rule}** "
               f"(config.yaml `progress.report_priority`)")
    if conflicts:
        st.dataframe([{"태스크": t.task_id, "태스크명": tasks[t.task_id].name if t.task_id in tasks else "",
                       "채택 값": t.actual, "채택 출처": t.source_file,
                       "다른 보고": ", ".join(f"{c.source_file} {c.progress:.0%}" for c in t.conflicts)}
                      for t in conflicts], hide_index=True, column_config={"채택 값": PCT})

        # 무엇이 충돌했는지 원문으로 확인: 태스크 하나를 골라 관련 보고서를 나란히 표시
        st.markdown("###### 🔍 충돌 내용 원문으로 확인")
        ct = st.selectbox("태스크 선택", conflicts, key="conflict_task",
                          format_func=lambda t: f"{t.task_id} {tasks[t.task_id].name if t.task_id in tasks else ''}"
                                                f" — 보고 {len(t.conflicts) + 1}건")
        by_file = {rep.source_file: rep for rep in r.reports}
        srcs = [(ct.source_file, ct.actual, True)] + [(c.source_file, c.progress, False) for c in ct.conflicts]
        cols = st.columns(len(srcs), gap="medium")
        for col, (fname, prog, adopted) in zip(cols, srcs):
            rep = by_file.get(fname)
            with col.container(border=True):
                st.markdown(f"{'✅ **채택**' if adopted else '↔️ 다른 보고'} · 진척률 **{prog:.0%}**")
                if rep:
                    st.caption(f"{TYPE_LABEL[rep.report_type]} · {who(rep)} · "
                               f"{rep.period.start:%m/%d}~{rep.period.end:%m/%d}  \n{fname}")
                    for it in (i for i in rep.items if i.task == ct.task_id):
                        st.markdown(f"보고서 표현: **“{it.task_text}”**"
                                    + (f"  \n차주 계획: {it.next_plan}" if it.next_plan else ""))
                else:
                    st.caption(fname)
                path = cfg.paths.reports / fname
                if path.exists():
                    with st.expander("원문 전체 보기"):
                        st.code(raw_text(str(path), path.stat().st_mtime), language=None, wrap_lines=True,
                                height=360)
                else:
                    st.caption("원본 파일이 보고서 폴더에 없습니다.")
    else:
        st.caption("없음")

# --- 4. 이슈·요청 ----------------------------------------------------------------------
with tab_issue:
    issues = sorted(r.normalized.issues, key=lambda i: (i.as_of, i.source_file), reverse=True)
    if issues:
        st.caption("보고서의 이슈·리스크 항목입니다. PM 페르소나 인사이트의 입력으로도 쓰입니다.")
        st.dataframe([{"날짜": i.as_of, "작성자": i.author or "-", "프로젝트": i.project or "", "내용": i.text,
                       "파일": i.source_file} for i in issues], hide_index=True,
                     column_config={"내용": st.column_config.TextColumn(width="large")})
    else:
        st.caption("없음")
