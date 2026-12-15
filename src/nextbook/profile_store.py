"""선호 프로필 저장소 (profiles 테이블).

DB에 프로필이 없으면 data/profiles/<user_id>.json을 초기 데이터로 넣는다.
필드 형식은 data/profiles/README.md 참고.
"""

import json

from psycopg.types.json import Jsonb

from nextbook.config import PROFILE_DIR
from nextbook.db import connect

BOOK_LISTS = ("read_books", "wishlist", "loans")
ALERT_LEVELS = ("quiet", "normal", "active")
REQUIRED_KEYS = (
    "user_id", "reader", "libraries", "interests", "exclude", "goal",
    "alert_level", "approval_required", *BOOK_LISTS,
)
MAX_LIBRARIES = 3


class ProfileError(ValueError):
    """프로필 형식이 맞지 않을 때."""


def validate_profile(profile: dict) -> None:
    """저장 전에 형식을 검사한다. 문제가 있으면 ProfileError."""
    missing = [k for k in REQUIRED_KEYS if k not in profile]
    if missing:
        raise ProfileError(f"빠진 필드: {missing}")
    if profile["alert_level"] not in ALERT_LEVELS:
        raise ProfileError(f"alert_level은 {ALERT_LEVELS} 중 하나: {profile['alert_level']!r}")
    if len(profile["libraries"]) > MAX_LIBRARIES:
        raise ProfileError(f"주 이용 도서관은 최대 {MAX_LIBRARIES}곳")
    for lib in profile["libraries"]:
        if not lib.get("lib_code"):
            raise ProfileError(f"도서관에 lib_code가 없음: {lib}")
    for name in BOOK_LISTS:
        for book in profile[name]:
            if not book.get("isbn13"):
                raise ProfileError(f"{name}의 책에 isbn13이 없음: {book}")


def _seed(user_id: str) -> dict | None:
    path = PROFILE_DIR / f"{user_id}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def load_profile(user_id: str = "sample") -> dict | None:
    """프로필을 읽는다. DB에 없으면 초기 데이터 파일로 만들어 저장한 뒤 돌려준다."""
    with connect() as conn:
        row = conn.execute("SELECT data FROM profiles WHERE user_id = %s", (user_id,)).fetchone()
    if row:
        return row["data"]
    seed = _seed(user_id)
    if seed is None:
        return None
    save_profile(seed)
    return seed


def save_profile(profile: dict) -> None:
    """프로필 전체를 저장한다 (있으면 덮어씀)."""
    validate_profile(profile)
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO profiles (user_id, data) VALUES (%s, %s)
            ON CONFLICT (user_id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()
            """,
            (profile["user_id"], Jsonb(profile)),
        )


def _require(user_id: str) -> dict:
    profile = load_profile(user_id)
    if profile is None:
        raise ProfileError(f"프로필 없음: {user_id}")
    return profile


def add_book(user_id: str, list_name: str, book: dict) -> dict:
    """읽은 책·찜한 책·대출 중인 책 목록에 추가한다. 같은 ISBN이 있으면 새 내용으로 바꾼다."""
    if list_name not in BOOK_LISTS:
        raise ProfileError(f"list_name은 {BOOK_LISTS} 중 하나: {list_name!r}")
    profile = _require(user_id)
    books = [b for b in profile[list_name] if b.get("isbn13") != book.get("isbn13")]
    profile[list_name] = [*books, book]
    save_profile(profile)
    return profile


def remove_book(user_id: str, list_name: str, isbn13: str) -> dict:
    """목록에서 책을 뺀다."""
    if list_name not in BOOK_LISTS:
        raise ProfileError(f"list_name은 {BOOK_LISTS} 중 하나: {list_name!r}")
    profile = _require(user_id)
    profile[list_name] = [b for b in profile[list_name] if b.get("isbn13") != isbn13]
    save_profile(profile)
    return profile
