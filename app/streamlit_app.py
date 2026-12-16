"""Streamlit 앱 진입점. 페이지: 선호 설정(Step 3-1), 알림함(Step 3-2).
겉모습은 책 테마(nextbook.ui.theme): 모든 페이지에 테마 CSS를 넣고, 세션 처음에는 표지가 열린다.

실행: uv run streamlit run app/streamlit_app.py
"""

import streamlit as st

from nextbook.ui import settings, theme

st.set_page_config(page_title="다음책")
page = st.navigation([
    st.Page(settings.render, title="선호 설정", url_path="settings", default=True),
    st.Page("inbox_page.py", title="알림함", url_path="inbox"),
])
theme.apply(settings.DEFAULT_USER)  # 세션 처음에는 기본 사용자 프로필에 저장된 책(테마)으로
page.run()
