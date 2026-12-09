"""Day 6: config.yaml LLM 스위치 저장 · 입력 변경 감지 · 업로드/보고서 페이지 동작."""
import os
import shutil
import time
from pathlib import Path

import pytest
import yaml
from streamlit.testing.v1 import AppTest

from core.config import DEFAULT_CONFIG, load_config, save_llm_switch
from core.pipeline import load_result

ROOT = Path(__file__).resolve().parents[1]
HAS_RESULT = (ROOT / "data/processed/pipeline_result.json").exists()


def test_save_llm_switch_keeps_comments(tmp_path):
    path = tmp_path / "config.yaml"
    shutil.copy(DEFAULT_CONFIG, path)
    before = path.read_text(encoding="utf-8").splitlines()

    save_llm_switch(False, "rule_only", path)
    after = path.read_text(encoding="utf-8").splitlines()
    raw = yaml.safe_load("\n".join(after))
    assert raw["llm"]["enabled"] is False and raw["llm"]["mode"] == "rule_only"
    changed = [(a, b) for a, b in zip(before, after) if a != b]
    assert len(before) == len(after) and len(changed) == 2          # 두 줄만 바뀜
    for old, new in changed:
        assert old.index("#") == new.index("#")                      # 주석 위치 유지
    assert raw["llm"]["models"]["parsing"]["temperature"] == 0.0     # 다른 값은 그대로

    save_llm_switch(True, "hybrid", path)
    assert path.read_text(encoding="utf-8").splitlines() == before


def test_save_llm_switch_rejects_bad_mode(tmp_path):
    path = tmp_path / "config.yaml"
    shutil.copy(DEFAULT_CONFIG, path)
    with pytest.raises(ValueError):
        save_llm_switch(True, "turbo", path)


@pytest.mark.skipif(not HAS_RESULT, reason="python -m core.pipeline 먼저 실행")
def test_stale_inputs_detects_report_changes(tmp_path, monkeypatch):
    import dashboard.common as common

    real = load_config()
    result = load_result(real.paths.processed)
    shutil.copytree(real.paths.hr_excel, tmp_path / "hr")
    shutil.copytree(real.paths.reports, tmp_path / "reports")
    cfg = real.model_copy(deep=True)
    cfg.paths.hr_excel, cfg.paths.reports = tmp_path / "hr", tmp_path / "reports"
    monkeypatch.setattr(common, "load_config", lambda: cfg)
    old = result.run.generated_at.timestamp() - 60                   # 복사본 mtime을 분석 이전으로
    for p in list((tmp_path / "hr").iterdir()) + list((tmp_path / "reports").iterdir()):
        os.utime(p, (old, old))
    assert common.stale_inputs(result) == []

    (tmp_path / "reports" / "주간보고_신규_20261204.txt").write_text("x", encoding="utf-8")
    next((tmp_path / "reports").glob("PM*.txt")).unlink()
    stale = common.stale_inputs(result)
    assert "보고서 추가 1개" in stale and "보고서 삭제 1개" in stale

    xlsx = next((tmp_path / "hr").glob("*.xlsx"))
    os.utime(xlsx, (time.time(), time.time()))
    assert any(s.startswith("HR 엑셀 변경") for s in common.stale_inputs(result))


@pytest.mark.skipif(not HAS_RESULT, reason="python -m core.pipeline 먼저 실행")
def test_reports_page_llm_doc_shows_rule_comparison():
    at = AppTest.from_file(str(ROOT / "views/reports.py"), default_timeout=60).run()
    llm_docs = [i for i, o in enumerate(at.selectbox[0].options) if "LLM" in o]
    if not llm_docs:
        pytest.skip("LLM으로 처리된 문서가 없음 (rule_only 결과)")
    at.selectbox[0].select_index(llm_docs[0]).run()
    assert not at.exception
    assert any(e.label.startswith("규칙 파서 결과와 비교") for e in at.expander)


@pytest.mark.skipif(not HAS_RESULT, reason="python -m core.pipeline 먼저 실행")
def test_session_llm_off_limits_insight_options():
    """사이드바 LLM 끄기(세션 한정) → 인사이트 페이지는 규칙 템플릿만 제공, config.yaml은 그대로."""
    at = AppTest.from_file(str(ROOT / "views/insights.py"), default_timeout=60)
    at.session_state["llm_enabled"] = False
    at.run()
    assert not at.exception
    assert all(sc.options == ["규칙 템플릿"] for sc in at.segmented_control)
