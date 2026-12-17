"""환경설정 페이지 (알림함 아래 메뉴): 내 책 고르기와 알림. 내용은 nextbook.ui.settings.render_env에 있다.

파일 페이지로 둔 이유: AppTest.switch_page()가 파일로 등록된 페이지만 전환할 수 있어서 (검사 스크립트).
"""

from nextbook.ui import settings

settings.render_env()
