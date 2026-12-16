"""Streamlit 앱 진입점. 페이지: 선호 설정(Step 3-1), 알림함(Step 3-2).

실행: uv run streamlit run app/streamlit_app.py
"""

import streamlit as st

from nextbook.ui import settings

st.set_page_config(page_title="다음책", page_icon="📚")
page = st.navigation([
    st.Page(settings.render, title="선호 설정", icon="⚙️", url_path="settings", default=True),
    st.Page("inbox_page.py", title="알림함", icon="📬", url_path="inbox"),
])
page.run()
