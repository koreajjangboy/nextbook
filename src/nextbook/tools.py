"""에이전트가 쓰는 읽기 도구. (1~2단계에서 정보나루 조회 도구를 추가)"""

import json

from langchain_core.tools import tool

from nextbook.config import PROFILE_DIR


@tool
def get_user_profile(user_id: str = "sample") -> str:
    """사용자의 선호 프로필(주 이용 도서관, 선호 주제, 제외 조건, 독서 목표, 알림 강도, 읽은 책/찜한 책)을 읽는다."""
    path = PROFILE_DIR / f"{user_id}.json"
    if not path.exists():
        return f"프로필 없음: {user_id}"
    return json.dumps(json.loads(path.read_text(encoding="utf-8")), ensure_ascii=False)


READ_TOOLS = [get_user_profile]
