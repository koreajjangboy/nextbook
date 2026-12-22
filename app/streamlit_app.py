"""Streamlit 앱 진입점. 하단 탭(v7 디자인): 홈(알림함, 첫 화면) · 책 찾기(도서 검색) · 내 책장(즐겨찾기) · 나의 도서관(주 이용 도서관).
선호 설정·환경설정(내 책 고르기·알림)은 홈 머리의 설정 단추·로고에서, 도서 정보는 책 카드에서 연다.
겉모습은 책 테마(nextbook.ui.theme): 모든 페이지에 테마 CSS를 넣고, 세션 처음에는 표지가 열린다.

실행: uv run streamlit run app/streamlit_app.py

순서가 중요하다: 테마 CSS와 표지를 화면 모듈(settings·inbox, 불러오는 데 약 0.8초)보다 먼저 그린다.
첫 요소가 0.5초 안에 오지 않으면 Streamlit이 회색 로딩 뼈대(stAppSkeleton)를 그렸다가 지워서,
표지가 나오기 전에 화면이 한 번 깜빡였다.
"""

import streamlit as st

from nextbook.ui import theme


st.set_page_config(page_title="다음책")
theme.apply(theme.session_user())  # 세션 처음에는 이 세션 사용자(기본 demo) 프로필에 저장된 책(테마)으로

# 화면 모듈은 각 페이지 파일이 불러온다 (표지를 먼저 그린 뒤)
page = st.navigation([
    st.Page("inbox_page.py", title="홈", url_path="inbox", default=True),
    st.Page("book_search_page.py", title="책 찾기", url_path="search"),
    st.Page("favorites_page.py", title="내 책장", url_path="favorites"),
    st.Page("settings_page.py", title="선호 설정", url_path="settings"),
    st.Page("libraries_page.py", title="나의 도서관", url_path="libraries"),
    st.Page("preferences_page.py", title="환경설정", url_path="preferences"),
    # 메뉴에 없는 페이지: 도서 검색·즐겨찾기의 책 카드에서 연다 (/book?isbn=…)
    st.Page("book_page.py", title="도서 정보", url_path="book", visibility="hidden"),
], position="hidden")  # 메뉴는 사이드바 대신 하단 탭 바 (사이드바에는 시연용 사용자 바꾸기만 남음)
theme.tabbar(page.url_path)
theme.remember_page(page.url_path)  # 선호 설정·환경설정의 '뒤로'가 돌아갈 화면
theme.settings_links(page.url_path)  # 오른쪽 위 선호 설정·환경설정 (홈·도서 정보 제외)
page.run()
