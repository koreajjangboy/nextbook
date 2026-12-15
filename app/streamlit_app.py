"""Streamlit 앱 진입점. (3단계에서 선호 설정·알림함 페이지를 채움)

실행: uv run streamlit run app/streamlit_app.py
"""

import streamlit as st

st.set_page_config(page_title="다음책", page_icon="📚")
st.title("다음책 — 도서관 독서 비서")
st.write("준비 중: 선호 설정 페이지, 알림함·추천 페이지")
