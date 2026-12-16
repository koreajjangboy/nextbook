"""Streamlit 앱 진입점. 페이지: 선호 설정(Step 3-1), 알림함(Step 3-2에서 채움).

실행: uv run streamlit run app/streamlit_app.py
"""

import streamlit as st

from nextbook.ui import settings


def inbox() -> None:
    st.title("알림함")
    st.info("준비 중: 판단 결과, 근거, 추천 카드 (Step 3-2)")


st.set_page_config(page_title="다음책", page_icon="📚")
page = st.navigation([
    st.Page(settings.render, title="선호 설정", icon="⚙️", url_path="settings", default=True),
    st.Page(inbox, title="알림함", icon="📬", url_path="inbox"),
])
page.run()
