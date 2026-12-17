"""강조색 검사용 위젯 모음 (U-6). 앱 페이지에 아직 없는 위젯(슬라이더·토글·진행 표시·스피너 등)도
테마 CSS가 config.toml primaryColor를 덮는지 보려고 scripts/check_accent.py가 따로 띄운다.
앱의 화면이 아니고 DB·외부 호출을 쓰지 않는다.
주소: ?theme=<테마 id>  (spin=1이면 맨 아래에서 스피너를 띄운 채 기다림)
"""

import time

import streamlit as st

from nextbook.ui import theme

tid = theme.get_theme(st.query_params.get("theme")).id
st.html(f"<style>{theme.theme_css(tid)}</style>")
st.title("강조색 위젯 모음")

tab_a, tab_b = st.tabs(["첫째 탭", "둘째 탭"], key="g_tabs")
with tab_a:
    st.checkbox("켜진 체크박스", value=True, key="g_cb_on")
    st.checkbox("꺼진 체크박스", key="g_cb_off")
    st.radio("라디오", ["가", "나", "다"], horizontal=True, key="g_radio")
    st.toggle("토글", value=True, key="g_toggle")
    st.slider("슬라이더", 0, 10, 4, key="g_slider")
    st.select_slider("고르기 슬라이더", ["하", "중", "상"], value="중", key="g_sslider")
    st.progress(40, text="진행 표시")
    with st.expander("펼침 목록", expanded=True):
        st.write("안쪽 글")
    st.selectbox("고르기", ["하나", "둘"], key="g_select")
    st.multiselect("여러 개", ["하나", "둘"], default=["하나"], key="g_multi")
    st.text_input("글자", key="g_text")
    st.text_area("긴 글자", key="g_area")
    st.number_input("숫자", value=3, key="g_num")
    st.button("주 버튼", type="primary", key="g_primary")
    st.button("버튼", key="g_btn")
    st.markdown("본문 속 [링크](#g)")
with tab_b:
    st.write("둘째 탭 내용")

if st.query_params.get("spin"):
    with st.spinner("찾고 있습니다..."):
        time.sleep(30)
