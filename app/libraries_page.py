"""주 이용 도서관 페이지: 도서관 검색·등록·우선순위. 내용은 nextbook.ui.settings.render_libraries에 있다.

파일 페이지로 둔 이유: AppTest.switch_page()가 파일로 등록된 페이지만 전환할 수 있어서 (검사 스크립트).
"""

from nextbook.ui import settings

settings.render_libraries()
