"""Streamlit 앱 진입점. 페이지(메뉴 순서): 알림함(Step 3-2, 첫 화면), 도서 검색, 즐겨찾기, 선호 설정(Step 3-1), 주 이용 도서관, 환경설정(내 책 고르기·알림).
겉모습은 책 테마(nextbook.ui.theme): 모든 페이지에 테마 CSS를 넣고, 세션 처음에는 표지가 열린다.

실행: uv run streamlit run app/streamlit_app.py

순서가 중요하다: 테마 CSS와 표지를 화면 모듈(settings·inbox, 불러오는 데 약 0.8초)보다 먼저 그린다.
첫 요소가 0.5초 안에 오지 않으면 Streamlit이 회색 로딩 뼈대(stAppSkeleton)를 그렸다가 지워서,
표지가 나오기 전에 화면이 한 번 깜빡였다.
"""

import streamlit as st

from nextbook.ui import theme

DEFAULT_USER = "demo"  # 세션 처음에 테마를 읽을 사용자 (settings.DEFAULT_USER와 같음)

st.set_page_config(page_title="다음책")
theme.apply(DEFAULT_USER)  # 세션 처음에는 기본 사용자 프로필에 저장된 책(테마)으로

# 화면 모듈은 각 페이지 파일이 불러온다 (표지를 먼저 그린 뒤)
page = st.navigation([
    st.Page("inbox_page.py", title="알림함", url_path="inbox", default=True),
    st.Page("book_search_page.py", title="도서 검색", url_path="search"),
    st.Page("favorites_page.py", title="즐겨찾기", url_path="favorites"),
    st.Page("settings_page.py", title="선호 설정", url_path="settings"),
    st.Page("libraries_page.py", title="주 이용 도서관", url_path="libraries"),
    st.Page("preferences_page.py", title="환경설정", url_path="preferences"),
    # 메뉴에 없는 페이지: 도서 검색·즐겨찾기의 책 카드에서 연다 (/book?isbn=…)
    st.Page("book_page.py", title="도서 정보", url_path="book", visibility="hidden"),
])
page.run()
