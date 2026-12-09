"""6. 데이터 업로드 — HR 엑셀 · 보고서(txt/pdf) · 페르소나 md 업로드/삭제, LLM 설정 저장, 파이프라인 실행."""
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import streamlit as st

from core.config import ROOT, load_config, save_llm_switch
from core.ingest.excel_loader import find_latest_excel, load_hr
from core.ingest.report_loader import SUPPORTED, load_report
from core.models import ReportType
from core.parse.matcher import Matcher
from core.parse.rule_parser import parse_report
from core.persona.loader import FOCUS_KEYS, PersonaError, load_personas, parse_persona
from dashboard.common import app_config, get_result, run_pipeline, stale_inputs

TYPE_LABEL = {ReportType.PERSONAL_WEEKLY: "개인 주간", ReportType.PERSONAL_DAILY: "개인 일일",
              ReportType.PM_WEEKLY: "PM 주간"}
SAMPLE_PERSONA = ROOT / "samples" / "personas" / "QA.md"

cfg = load_config()
ss = st.session_state
ss.setdefault("upload_round", 0)          # 저장 후 업로더를 비우기 위한 키 접미사


def flash(msg: str, icon: str = "✅") -> None:
    ss.setdefault("flash", []).append((msg, icon))


def done_and_rerun(msg: str, icon: str = "✅") -> None:
    flash(msg, icon)
    ss.upload_round += 1
    st.rerun()


def safe_name(name: str) -> str:
    return Path(name).name.strip()


def write_temp(folder: Path, upload) -> Path:
    path = folder / safe_name(upload.name)
    path.write_bytes(upload.getvalue())
    return path


def file_rows(paths: list[Path], used: set[str]) -> list[dict]:
    return [{"파일": p.name, "형식": p.suffix[1:].upper(), "크기(KB)": round(p.stat().st_size / 1024, 1),
             "수정": datetime.fromtimestamp(p.stat().st_mtime).strftime("%m/%d %H:%M"),
             "분석 반영": "✅" if p.name in used else "—"} for p in paths]


@st.cache_resource(show_spinner=False)
def matcher_for(path: str, mtime: float) -> Matcher | None:
    try:
        return Matcher(load_hr(path, cfg.base_date))
    except Exception:
        return None


# -----------------------------------------------------------------------------
st.title("데이터 업로드")
st.caption("HR 엑셀·보고서·페르소나 md를 올리고 파이프라인을 실행합니다. 파일은 `data/raw/`와 `personas/` 폴더에 저장됩니다.")
for msg, icon in ss.pop("flash", []):
    st.toast(msg, icon=icon)

result = get_result()
stale = stale_inputs(result) if result else []

tab_hr, tab_rep, tab_per = st.tabs(["📊 HR 엑셀", "📄 보고서 (txt·pdf)", "🧭 페르소나 (md)"])

# --- 1. HR 엑셀 ---------------------------------------------------------------------
with tab_hr:
    hr_dir = cfg.paths.hr_excel
    hr_dir.mkdir(parents=True, exist_ok=True)
    st.caption("시트 4개(인력 / 프로젝트 / WBS / 투입계획)가 있는 엑셀. 폴더에 여러 개면 **가장 최근에 저장한 파일**을 사용합니다.")
    up = st.file_uploader("HR 엑셀 업로드", type=["xlsx"], key=f"up_hr_{ss.upload_round}")
    if up is not None:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                hr = load_hr(write_temp(Path(tmp), up), cfg.base_date)
            except Exception as e:
                st.error(f"엑셀을 읽지 못했습니다 — {e}", icon="🚫")
                hr = None
        if hr is not None:
            exists = (hr_dir / safe_name(up.name)).exists()
            st.success(f"형식 확인 완료: 인력 {len(hr.employees)}명 · 프로젝트 {len(hr.projects)}개 · "
                       f"태스크 {len(hr.tasks)}개 · 투입계획 {len(hr.allocations)}칸"
                       + (" (같은 이름 파일을 덮어씁니다)" if exists else ""), icon="✅")
            if st.button("저장", type="primary", key="save_hr"):
                (hr_dir / safe_name(up.name)).write_bytes(up.getvalue())
                done_and_rerun(f"HR 엑셀 저장: {safe_name(up.name)}")

    files = sorted((p for p in hr_dir.glob("*.xlsx") if not p.name.startswith("~$")),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    st.markdown(f"##### 저장된 HR 엑셀 ({len(files)})")
    if files:
        latest = find_latest_excel(hr_dir).name
        for p in files:
            c1, c2 = st.columns([5, 1], vertical_alignment="center")
            tag = " · **사용 중**" if p.name == latest else ""
            c1.markdown(f"`{p.name}` — {p.stat().st_size / 1024:.0f} KB · "
                        f"{datetime.fromtimestamp(p.stat().st_mtime):%m/%d %H:%M}{tag}")
            if c2.button("삭제", key=f"del_hr_{p.name}", width="stretch", disabled=len(files) == 1,
                         help="마지막 남은 엑셀은 삭제할 수 없습니다" if len(files) == 1 else None):
                p.unlink()
                done_and_rerun(f"삭제: {p.name}", "🗑️")
    else:
        st.info("HR 엑셀이 없습니다. 파이프라인을 실행하려면 하나 이상 필요합니다.")

# --- 2. 보고서 ----------------------------------------------------------------------
with tab_rep:
    rep_dir = cfg.paths.reports
    rep_dir.mkdir(parents=True, exist_ok=True)
    st.caption("개인 주간·일일보고와 PM 주간보고(.txt / .pdf). 업로드하면 규칙 파서로 미리 읽어 유형·작성자·신뢰도를 보여 줍니다.")
    ups = st.file_uploader("보고서 업로드 (여러 개 선택 가능)", type=[e[1:] for e in sorted(SUPPORTED)],
                           accept_multiple_files=True, key=f"up_rep_{ss.upload_round}")
    if ups:
        try:
            latest_hr = find_latest_excel(cfg.paths.hr_excel)
            matcher = matcher_for(str(latest_hr), latest_hr.stat().st_mtime)
        except FileNotFoundError:
            matcher = None
        thr = cfg.llm.hybrid_confidence_threshold
        rows, ok = [], []
        with tempfile.TemporaryDirectory() as tmp:
            for u in ups:
                name = safe_name(u.name)
                row = {"파일": name, "상태": "신규" if not (rep_dir / name).exists() else "덮어쓰기"}
                try:
                    raw = load_report(write_temp(Path(tmp), u))
                    if not raw.text.strip():
                        raise ValueError("텍스트가 없습니다 (스캔 이미지 PDF일 수 있음)")
                    if matcher is not None:
                        p = parse_report(raw, matcher)
                        row.update({"유형": TYPE_LABEL[p.report_type],
                                    "작성자·프로젝트": p.project if p.report_type == ReportType.PM_WEEKLY else p.author,
                                    "기간": f"{p.period.start:%m/%d}~{p.period.end:%m/%d}", "항목": len(p.items),
                                    "규칙 신뢰도": p.confidence,
                                    "처리 예상": "hybrid면 LLM 재처리" if p.confidence < thr else "규칙으로 충분"})
                    ok.append(u)
                except Exception as e:
                    row.update({"상태": "❌ 오류", "처리 예상": str(e)[:80]})
                rows.append(row)
        st.dataframe(rows, hide_index=True, column_config={
            "규칙 신뢰도": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1)})
        if matcher is None:
            st.caption("HR 엑셀이 없어 유형·신뢰도 미리보기는 생략했습니다.")
        if st.button(f"{len(ok)}개 저장", type="primary", disabled=not ok, key="save_rep"):
            for u in ok:
                (rep_dir / safe_name(u.name)).write_bytes(u.getvalue())
            done_and_rerun(f"보고서 {len(ok)}개 저장")

    files = sorted(p for p in rep_dir.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED)
    used = {rep.source_file for rep in result.reports} if result else set()
    head, act = st.columns([3, 2], vertical_alignment="bottom")
    head.markdown(f"##### 저장된 보고서 ({len(files)})")
    if files:
        event = st.dataframe(file_rows(files, used), hide_index=True, on_select="rerun",
                             selection_mode="multi-row", key="rep_table", height=min(38 + 35 * len(files), 420))
        picked = [files[i] for i in event.selection.rows] if event and event.selection else []
        b1, b2 = act.columns(2)
        if b1.button(f"선택 삭제 ({len(picked)})", disabled=not picked, width="stretch",
                     help="표 왼쪽 체크박스로 선택"):
            for p in picked:
                p.unlink(missing_ok=True)
            done_and_rerun(f"보고서 {len(picked)}개 삭제", "🗑️")
        with b2.popover("전체 삭제", width="stretch"):
            st.markdown(f"보고서 **{len(files)}개**를 모두 삭제합니다. 되돌릴 수 없습니다.")
            if st.button("삭제 확인", type="primary", key="del_all_rep"):
                for p in files:
                    p.unlink(missing_ok=True)
                done_and_rerun(f"보고서 {len(files)}개 전체 삭제", "🗑️")
    else:
        st.info("보고서가 없습니다. 위에서 업로드하세요.")

# --- 3. 페르소나 ---------------------------------------------------------------------
with tab_per:
    per_dir = cfg.paths.personas
    per_dir.mkdir(parents=True, exist_ok=True)
    personas, errors = load_personas(per_dir)
    st.caption("`personas/` 폴더에 있는 md 파일만 페르소나로 동작합니다. 추가하면 인사이트 페이지에 탭이 생기고, "
               "삭제하면 사라집니다 (코드 수정 없음).")
    up = st.file_uploader("페르소나 md 업로드", type=["md"], key=f"up_per_{ss.upload_round}")
    if up is not None:
        name = safe_name(up.name)
        try:
            p = parse_persona(up.getvalue().decode("utf-8-sig"), name)
            clash = next((x for x in personas if x.id == p.id and x.file != name), None)
            if clash:
                raise PersonaError(f"id '{p.id}'가 이미 {clash.file}에서 쓰이고 있습니다. frontmatter의 id를 바꾸세요")
        except (PersonaError, UnicodeDecodeError) as e:
            st.error(f"페르소나 형식 오류 — {e}", icon="🚫")
        else:
            over = (per_dir / name).exists()
            st.success(f"{p.icon} **{p.name}** (id `{p.id}`) · 관점 지표 {', '.join(p.focus)}"
                       + (" · 같은 이름 파일을 덮어씁니다" if over else ""), icon="✅")
            if st.button("저장", type="primary", key="save_per"):
                (per_dir / name).write_bytes(up.getvalue())
                done_and_rerun(f"페르소나 추가: {p.name} → 인사이트 페이지에서 '생성'을 누르세요")

    st.markdown(f"##### 활성 페르소나 ({len(personas)})")
    for p in personas:
        with st.container(border=True):
            c1, c2, c3 = st.columns([5, 1, 1], vertical_alignment="center")
            c1.markdown(f"{p.icon} **{p.name}** · `{p.file}`  \n"
                        + " ".join(f"`{f}`" for f in p.focus) + (f" · {', '.join(p.output)}" if p.output else ""))
            c2.download_button("받기", (per_dir / p.file).read_bytes(), file_name=p.file, mime="text/markdown",
                               key=f"dl_{p.file}", width="stretch")
            if c3.button("삭제", key=f"del_per_{p.file}", width="stretch"):
                (per_dir / p.file).unlink(missing_ok=True)
                done_and_rerun(f"페르소나 삭제: {p.name} (탭이 사라집니다)", "🗑️")
    for e in errors:
        st.warning(f"로드 실패 — {e}", icon="⚠️")
    if not personas:
        st.info("활성 페르소나가 없습니다. 인사이트 페이지에 탭이 표시되지 않습니다.")

    with st.expander("새 페르소나 만들기 (형식 안내 · 샘플)"):
        st.markdown("맨 위 `---` 사이에 frontmatter, 그 아래 본문(역할·판단 기준·출력 형식)을 씁니다. "
                    "본문은 LLM 모드에서 시스템 프롬프트로, `focus`는 규칙 모드와 LLM 입력 데이터 선택에 쓰입니다.")
        st.dataframe([{"focus 키": k, "의미": v} for k, v in FOCUS_KEYS.items()], hide_index=True)
        if SAMPLE_PERSONA.exists():
            sample = SAMPLE_PERSONA.read_text(encoding="utf-8")
            s1, s2 = st.columns(2)
            s1.download_button("샘플 QA.md 받기", sample.encode("utf-8"), file_name="QA.md", mime="text/markdown",
                               width="stretch")
            if s2.button("샘플을 바로 추가", width="stretch", disabled=(per_dir / "QA.md").exists()):
                (per_dir / "QA.md").write_text(sample, encoding="utf-8")
                done_and_rerun("페르소나 추가: QA 품질 담당자")
            st.code(sample, language="markdown")

# --- 4. 실행 ------------------------------------------------------------------------
st.divider()
st.subheader("분석 실행")
run_cfg = app_config()
llm_on = run_cfg.llm.enabled and run_cfg.llm.mode != "rule_only"
c1, c2 = st.columns([3, 2], gap="large")
with c1:
    if result is None:
        st.info("아직 분석 결과가 없습니다.")
    elif stale:
        st.warning("마지막 분석 이후 입력이 바뀌었습니다: " + ", ".join(stale), icon="🔄")
    else:
        st.success(f"입력 파일이 마지막 분석({result.run.generated_at:%m/%d %H:%M})과 같습니다.", icon="✅")
    roles = []
    for role, label in (("parsing", "파싱"), ("reasoning", "판단")):
        spec = run_cfg.llm.models.get(role)
        state = "🟢" if run_cfg.llm.role_available(role) else "⚪ 규칙"
        roles.append(f"{label} {state} `{spec.name}`" if spec else f"{label} ⚪")
    st.markdown(f"**기준일** {ss.get('base_date', cfg.base_date)} · **LLM** {'🟢 켜짐' if llm_on else '⚪ 꺼짐 (토큰 0)'}"
                f" · **모드** `{run_cfg.llm.mode if llm_on else 'rule_only'}`  \n" + " · ".join(roles))
    st.caption("기준일·LLM 사용·처리 모드는 왼쪽 사이드바에서 바꿉니다. LLM 결과는 캐시되므로 같은 입력을 다시 실행하면 토큰을 쓰지 않습니다.")
    if st.button("파이프라인 실행", type="primary", icon="▶️", key="run_upload"):
        run_pipeline()
        st.rerun()
with c2:
    with st.container(border=True):
        st.markdown("**LLM 설정을 config.yaml에 저장**")
        st.caption(f"현재 파일: enabled `{str(cfg.llm.enabled).lower()}` · mode `{cfg.llm.mode}`. "
                   "저장하면 다음 실행·CLI에도 적용됩니다.")
        new_mode = run_cfg.llm.mode if ss.get("llm_mode", "config") != "config" else cfg.llm.mode
        same = run_cfg.llm.enabled == cfg.llm.enabled and new_mode == cfg.llm.mode
        if st.button(f"enabled={str(run_cfg.llm.enabled).lower()}, mode={new_mode} 저장", disabled=same,
                     width="stretch", help="사이드바 설정이 config.yaml과 같으면 비활성화됩니다"):
            save_llm_switch(run_cfg.llm.enabled, new_mode)
            flash("config.yaml 저장 완료")
            st.rerun()

with st.expander("목업 데이터 복원 (데모 리허설용)"):
    st.markdown("샘플 HR 엑셀과 보고서 33개를 다시 만들어 `data/raw/`에 덮어씁니다. "
                "**보고서 폴더의 기존 txt·pdf는 모두 지워집니다.** 페르소나는 건드리지 않습니다.")
    st.caption("업로드 시연용 파일만 따로 만들려면: `python -m scripts.generate_mock_data --out demo_upload`")
    if st.button("목업 데이터 다시 만들기", key="restore_mock"):
        with st.spinner("목업 데이터 생성 중…"):
            proc = subprocess.run([sys.executable, "-m", "scripts.generate_mock_data", "--clean"], cwd=ROOT,
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if proc.returncode == 0:
            done_and_rerun("목업 데이터 복원 완료 → 파이프라인을 실행하세요")
        else:
            st.error(f"생성 실패:\n\n```\n{proc.stderr[-1500:]}\n```")
