"""대시보드 스모크 테스트: 각 페이지가 예외 없이 렌더링되는지 (헤드리스 AppTest)."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "data/processed/pipeline_result.json"
pytestmark = pytest.mark.skipif(not RESULT.exists(), reason="python -m core.pipeline 먼저 실행")


@pytest.mark.parametrize("page", ["views/chat.py", "views/overview.py", "views/project_gantt.py", "views/people.py",
                                  "views/insights.py", "views/reports.py", "views/upload.py"])
def test_page_renders(page):
    at = AppTest.from_file(str(ROOT / page), default_timeout=30).run()
    assert not at.exception, at.exception
    assert len(at.title) == 1


def test_app_entry_renders():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
    assert not at.exception, at.exception
    assert at.sidebar.button[0].label == "파이프라인 실행"


def test_insights_tabs_follow_persona_files():
    at = AppTest.from_file(str(ROOT / "views/insights.py"), default_timeout=30).run()
    assert [t.label.split(" ", 1)[1] for t in at.tabs][:3] == ["HR 인사 담당자", "PM 프로젝트 관리자", "BU 영업 담당자"]


def test_gantt_filters_empty_selection():
    at = AppTest.from_file(str(ROOT / "views/project_gantt.py"), default_timeout=30).run()
    at.multiselect[0].set_value([]).run()
    assert not at.exception and at.info[0].value.startswith("프로젝트를")
