"""화면에 보여 줄 이름과 조사.

도서관 이름: 저장된 이름(프로필·DB·정보나루)은 그대로 두고 보여 줄 때만 줄인다.

- 앞의 'OO교육청' 부분을 뗀다: '서울특별시교육청구로도서관' → '구로도서관',
  '경기도교육청 평택도서관' → '평택도서관'. 떼고 나면 빈 이름이면 원래 이름.
"""

import re

_EDU_OFFICE = re.compile(r"^\s*\S*?교육청\s*")


def short_library_name(name: str | None) -> str | None:
    if not name:
        return name
    short = _EDU_OFFICE.sub("", name, count=1).strip()
    return short or name


def with_object_particle(word: str) -> str:
    """마지막 글자의 받침에 맞춰 '을' 또는 '를'을 붙인다. 한글로 끝나지 않으면 '을(를)'."""
    last = word[-1:]
    if not "가" <= last <= "힣":
        return f"{word}을(를)"
    return word + ("을" if (ord(last) - ord("가")) % 28 else "를")
