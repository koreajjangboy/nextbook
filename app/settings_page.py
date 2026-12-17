"""선호 설정 페이지 (Step 3-1). 내용은 nextbook.ui.settings.render에 있다.

파일 페이지로 둔 이유: AppTest.switch_page()가 파일로 등록된 페이지만 전환할 수 있어서
(검사에서 환경설정에 다녀온 뒤 이 페이지로 돌아옴).
"""

from nextbook.ui import settings

settings.render()
