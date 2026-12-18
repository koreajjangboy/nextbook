"""선호 프로필 저장소 (profiles 테이블).

DB에 프로필이 없으면 data/profiles/<user_id>.json을 초기 데이터로 넣는다.
필드 형식은 data/profiles/README.md 참고.
"""

import json
from datetime import date

from psycopg.types.json import Jsonb

from nextbook.config import PROFILE_DIR
from nextbook.db import connect

BOOK_LISTS = ("read_books", "wishlist", "loans")
ALERT_LEVELS = ("quiet", "normal", "active")
REQUIRED_KEYS = (
    "user_id", "reader", "libraries", "interests", "exclude",
    "alert_level", "approval_required", *BOOK_LISTS,
)
# 지금은 쓰지 않는 필드. 예전에 저장된 프로필에 있어도 불러올 때 무시하고 저장할 때 뺀다.
# goal(독서 목표)은 12/17, interests.dtl_kdc(관심 세부 주제, 화면에 없음)는 12/18 결정
DROPPED_KEYS = ("goal",)
DROPPED_INTEREST_KEYS = ("dtl_kdc",)
# 주 이용 도서관 수는 제한하지 않는다 (12/15 결정). 감지기 호출량은 도서관 수에 비례한다.
NEARBY_RADIUS_KM = (1, 10)  # 근처 도서관 찾기 반경 범위
DEFAULT_RADIUS_KM = 3
# 화면 겉모습 '내 책 고르기' (선택 항목, 없으면 첫 번째). 이름·CSS는 nextbook.ui.theme.THEMES
# giftwrap은 이벤트 테마: 기간(12/1~12/25)에만 화면에서 고를 수 있고, 기간이 끝나면 고르기 전 책으로 보임 (U-8)
UI_THEMES = ("manuscript", "seonjang", "passport", "giftwrap")
EVENT_UI_THEMES = ("giftwrap",)  # 기간이 있는 테마 (theme.THEMES의 period와 같아야 함, check_theme.py가 확인)
NEW_USER_UI_THEME = "passport"  # 신규 사용자의 처음 책 (초기 데이터 파일에 ui_theme이 없으면 이 값, U-8)


class ProfileError(ValueError):
    """프로필 형식이 맞지 않을 때."""


def validate_profile(profile: dict) -> None:
    """저장 전에 형식을 검사한다. 문제가 있으면 ProfileError."""
    missing = [k for k in REQUIRED_KEYS if k not in profile]
    if missing:
        raise ProfileError(f"빠진 필드: {missing}")
    if profile["alert_level"] not in ALERT_LEVELS:
        raise ProfileError(f"alert_level은 {ALERT_LEVELS} 중 하나: {profile['alert_level']!r}")
    codes = [lib.get("lib_code") for lib in profile["libraries"]]
    if not all(codes):
        raise ProfileError(f"lib_code가 없는 도서관이 있음: {profile['libraries']}")
    if len(set(codes)) != len(codes):
        raise ProfileError("같은 도서관이 두 번 등록됨")

    # 근처 도서관 찾기 설정 (선택 항목)
    point = profile.get("home_point")
    if point is not None:
        lat, lon = point.get("lat"), point.get("lon")
        if not (isinstance(lat, (int, float)) and -90 <= lat <= 90
                and isinstance(lon, (int, float)) and -180 <= lon <= 180):
            raise ProfileError(f"home_point의 위도·경도가 올바르지 않음: {point}")
    radius = profile.get("nearby_radius_km", DEFAULT_RADIUS_KM)
    low, high = NEARBY_RADIUS_KM
    if not (isinstance(radius, (int, float)) and low <= radius <= high):
        raise ProfileError(f"nearby_radius_km는 {low}~{high} 사이: {radius!r}")
    if "ui_theme" in profile and profile["ui_theme"] not in UI_THEMES:
        raise ProfileError(f"ui_theme은 {UI_THEMES} 중 하나: {profile['ui_theme']!r}")
    # 이벤트 테마를 고르기 전 책과 이번 기간 끝 날짜 (선택 항목, ui_theme이 이벤트 테마일 때만)
    before, until = profile.get("ui_theme_before_event"), profile.get("ui_theme_event_until")
    if (before is not None or until is not None) and profile.get("ui_theme") not in EVENT_UI_THEMES:
        raise ProfileError("ui_theme_before_event·ui_theme_event_until은 ui_theme이 이벤트 테마일 때만")
    regular = tuple(t for t in UI_THEMES if t not in EVENT_UI_THEMES)
    if before is not None and before not in regular:
        raise ProfileError(f"ui_theme_before_event는 {regular} 중 하나: {before!r}")
    if until is not None:
        try:
            date.fromisoformat(until)
        except (TypeError, ValueError):
            raise ProfileError(f"ui_theme_event_until은 'YYYY-MM-DD': {until!r}") from None
    for name in BOOK_LISTS:
        for book in profile[name]:
            if not book.get("isbn13"):
                raise ProfileError(f"{name}의 책에 isbn13이 없음: {book}")


def without_dropped(profile: dict) -> dict:
    """쓰지 않는 필드(DROPPED_KEYS, interests의 DROPPED_INTEREST_KEYS)를 뺀 사본. 원본은 바꾸지 않는다."""
    out = {k: v for k, v in profile.items() if k not in DROPPED_KEYS}
    if isinstance(out.get("interests"), dict):
        out["interests"] = {k: v for k, v in out["interests"].items() if k not in DROPPED_INTEREST_KEYS}
    return out


def read_seed(user_id: str) -> dict | None:
    """초기 데이터 파일 data/profiles/<user_id>.json (쓰지 않는 필드는 뺌). 없으면 None.
    화면 테마(ui_theme)가 없으면 신규 사용자 책(NEW_USER_UI_THEME, 독서 여권)으로 채운다."""
    path = PROFILE_DIR / f"{user_id}.json"
    if not path.exists():
        return None
    profile = without_dropped(json.loads(path.read_text(encoding="utf-8")))
    profile.setdefault("ui_theme", NEW_USER_UI_THEME)
    return profile


def load_profile(user_id: str = "sample") -> dict | None:
    """프로필을 읽는다. DB에 없으면 초기 데이터 파일로 만들어 저장한 뒤 돌려준다.
    DB에 예전 필드(DROPPED_KEYS)가 남아 있어도 돌려주는 값에서는 뺀다 (DB는 다음 저장 때 자연히 빠짐)."""
    with connect() as conn:
        row = conn.execute("SELECT data FROM profiles WHERE user_id = %s", (user_id,)).fetchone()
    if row:
        return without_dropped(row["data"])
    seed = read_seed(user_id)
    if seed is None:
        return None
    save_profile(seed)
    return seed


def save_profile(profile: dict) -> None:
    """프로필 전체를 저장한다 (있으면 덮어씀). 쓰지 않는 필드(DROPPED_KEYS)는 빼고 저장한다."""
    profile = without_dropped(profile)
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
