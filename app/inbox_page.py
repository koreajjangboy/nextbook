"""알림함 페이지 (Step 3-2). 내용은 nextbook.ui.inbox에 있다.

파일 페이지로 둔 이유: AppTest.switch_page()가 파일로 등록된 페이지만 전환할 수 있어서 (scripts/check_inbox_page.py).
"""

from nextbook.ui import inbox

inbox.render()
