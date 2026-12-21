# 개발 규칙

## 화면: 버튼·글자 입력 칸은 테마 적용이 기본

- 새로 만드는 버튼(`st.button` 등)과 글자 입력 칸(`st.text_input`, `st.text_area`, `st.number_input`, `st.selectbox`, `st.multiselect` 등)은 처음부터 책 테마(`src/nextbook/ui/themes/`)를 따라야 한다. Streamlit 기본 모양(흰 바탕, Source Sans 글꼴, 기본 글자색, config.toml 강조색)이 화면에 남으면 안 된다. 모서리 모양은 v7 디자인(`base.css`의 'v7 디자인' 절, 둥근 입력·버튼)을 따른다.
- 공통 모양은 `themes/base.css`의 '버튼·글자 입력 칸의 기본 테마' 규칙이 위치(본문·사이드바·펼친 목록)와 상관없이 입힌다. 따로 꾸밀 때도 색·글꼴·그림은 테마 변수(`--nb-*`)로만 쓰고, 테마마다 달라야 하는 그림은 변수를 새로 만들어 네 테마 CSS에 모두 채운다(`theme.REQUIRED_VARS`).
- 새 요소의 HTML 구조가 공통 규칙에 걸리지 않으면(다른 data-testid, body 아래에 따로 그려지는 팝업 등) `base.css`에 규칙을 더한다.
- 확인: `.venv/Scripts/python.exe scripts/shot_controls.py`를 실행해 결과가 '모두 테마 적용'인지 본다. 테마 4종 × 모든 페이지의 버튼·입력 칸 스타일을 재고, 화면은 `logs/shots/controls_*.png`로 남는다. 새 페이지나 펼쳐야 보이는 요소를 만들면 이 스크립트의 `PAGES`에도 더한다.
