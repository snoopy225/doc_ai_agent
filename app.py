"""HR·프로젝트 통합 대시보드 (Streamlit 엔트리포인트).

실행:  .venv\\Scripts\\streamlit run app.py
"""
import streamlit as st

from dashboard.common import get_result, sidebar

st.set_page_config(page_title="HR·프로젝트 통합 대시보드", page_icon="📊", layout="wide")

pages = {
    "현황": [
        st.Page("views/overview.py", title="개요", icon="🏠", default=True),
        st.Page("views/project_gantt.py", title="프로젝트 간트", icon="📅"),
        st.Page("views/people.py", title="인력 간트·포화도", icon="👥"),
    ],
}
nav = st.navigation(pages)
sidebar(get_result())
nav.run()
