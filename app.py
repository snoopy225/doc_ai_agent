"""HR·프로젝트 통합 대시보드 (Streamlit 엔트리포인트).

실행:  .venv\\Scripts\\streamlit run app.py
"""
import streamlit as st

from dashboard.common import get_result, sidebar

st.set_page_config(page_title="HR·프로젝트 통합 대시보드", page_icon="📊", layout="wide")

pages = {
    "어시스턴트": [
        st.Page("views/chat.py", title="AI 어시스턴트", icon="💬", default=True),
    ],
    "현황": [
        st.Page("views/overview.py", title="개요", icon="🏠"),
        st.Page("views/project_gantt.py", title="프로젝트 일정·진행 간트", icon="📅"),
        st.Page("views/people.py", title="인력 간트·포화도", icon="👥"),
    ],
    "분석": [
        st.Page("views/reports.py", title="보고서 분석", icon="📄"),
        st.Page("views/insights.py", title="역할별 인사이트", icon="🧭"),
    ],
    "관리": [
        st.Page("views/upload.py", title="데이터 업로드", icon="📤"),
    ],
}
nav = st.navigation(pages)
sidebar(get_result())
nav.run()
