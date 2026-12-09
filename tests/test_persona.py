"""페르소나 로더·엔진 테스트 (규칙 모드 — 토큰 0)."""
from pathlib import Path

import pytest

from core.config import load_config
from core.persona.engine import build_context, generate_all, next_friday, rule_insight
from core.persona.loader import PersonaError, load_personas, parse_persona

ROOT = Path(__file__).resolve().parents[1]

VALID = """---
name: 테스트 담당자
id: T
focus: [schedule, unknown_key]
---
# 역할
테스트용 페르소나
"""


def test_parse_persona_and_unknown_focus():
    p = parse_persona(VALID, "T.md")
    assert p.id == "T" and p.focus == ["schedule"] and p.body.startswith("# 역할")


@pytest.mark.parametrize("text", ["# 역할만 있음", "---\nname: x\nfocus: []\n---\n본문", "---\nname: x\nfocus: [schedule]\n---\n"])
def test_parse_persona_errors(text):
    with pytest.raises(PersonaError):
        parse_persona(text, "bad.md")


def test_load_personas_folder(tmp_path):
    (tmp_path / "A.md").write_text(VALID.replace("id: T", "id: A"), encoding="utf-8")
    (tmp_path / "B.md").write_text("깨진 파일", encoding="utf-8")
    (tmp_path / "C.md").write_text(VALID.replace("id: T", "id: A"), encoding="utf-8")   # id 중복
    (tmp_path / "note.txt").write_text(VALID, encoding="utf-8")                          # md가 아니면 무시
    personas, errors = load_personas(tmp_path)
    assert [p.id for p in personas] == ["A"] and len(errors) == 2


def test_default_personas_exist():
    personas, errors = load_personas(ROOT / "personas")
    assert {p.id for p in personas} >= {"HR", "PM", "BU"} and not errors


def test_next_friday():
    from datetime import date
    assert next_friday(date(2026, 12, 4)) == date(2026, 12, 11)      # 금요일 → 다음 주 금요일
    assert next_friday(date(2026, 12, 7)) == date(2026, 12, 11)


@pytest.mark.skipif(not any((ROOT / "data/raw/hr").glob("*.xlsx")), reason="generate_mock_data.py 먼저 실행")
def test_rule_insights_on_mock(tmp_path):
    from core.pipeline import run

    cfg = load_config()
    cfg.llm.mode = "rule_only"
    cfg.paths.processed = tmp_path
    r = run(cfg, insights=False)
    personas = {p.id: p for p in load_personas(ROOT / "personas")[0]}

    hr = rule_insight(personas["HR"], r)
    text = " ".join(hr.summary) + " ".join(a.action for a in hr.actions)
    assert hr.mode == "rule" and len(hr.summary) <= 3
    assert "이서연" in text and "장하은" in text and "강서윤" in text            # 과부하 2명 + 같은 직무 이관 후보

    pm = rule_insight(personas["PM"], r)
    assert "P03" in pm.summary[0] and pm.risks[0].severity == "높음"
    assert any("P03-T0" in a.action for a in pm.actions)

    bu = rule_insight(personas["BU"], r)
    assert any("P03" in rk.target for rk in bu.risks)
    assert "P02" not in " ".join(rk.target for rk in bu.risks)                 # 사내 프로젝트는 납기 리스크 대상 아님

    ctx = build_context(r, ["allocation"])
    assert ctx["reallocation"][0]["candidates"]                               # 이서연 → 강서윤
    assert "delayed_tasks" not in ctx                                         # focus에 없는 지표는 빼고 전달

    insights, errors = generate_all(r, cfg)                                   # rule_only → LLM 호출 없음
    assert {i.persona_id for i in insights} >= {"HR", "PM", "BU"} and all(i.mode == "rule" for i in insights)
