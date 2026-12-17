"""에이전트가 쓰는 읽기 도구."""

import json

from langchain_core.tools import tool

from nextbook import history_store, library_api, library_store, nearby, profile_store
from nextbook.db import DatabaseNotConfigured


def _dump(data) -> str:
    # 이력에는 datetime이 들어 있어 문자열로 바꿔 직렬화한다.
    return json.dumps(data, ensure_ascii=False, default=str)


def _load_profile(user_id: str) -> dict | None:
    try:
        return profile_store.load_profile(user_id)
    except DatabaseNotConfigured:
        # DB 없이 돌릴 때(재현·테스트)는 초기 데이터 파일을 읽는다 (쓰지 않는 필드는 뺌).
        return profile_store.read_seed(user_id)


@tool
def get_user_profile(user_id: str = "sample") -> str:
    """사용자의 선호 프로필(주 이용 도서관, 선호 주제, 관심 키워드, 제외 조건, 알림 강도, 읽은 책/찜한 책)을 읽는다."""
    profile = _load_profile(user_id)
    if profile is None:
        return f"프로필 없음: {user_id}"
    return _dump(profile)


@tool
def check_book_availability(lib_code: str, isbn13: str) -> str:
    """특정 도서관이 책을 소장하는지, 지금 대출 가능한지 조회한다. 대출 가능 여부는 조회일 전날 기준이다."""
    try:
        return _dump(library_api.book_exists(lib_code, isbn13))
    except library_api.LibraryAPIError as e:
        return f"조회 실패: {e}"


@tool
def get_book_detail(isbn13: str) -> str:
    """ISBN으로 도서명, 저자, 출판사, 주제분류(KDC), 책소개를 조회한다. 선호 주제·제외 조건과 맞는지 판단할 때 쓴다."""
    try:
        return _dump(library_api.book_detail(isbn13))
    except library_api.LibraryAPIError as e:
        return f"조회 실패: {e}"


@tool
def get_new_arrivals(lib_code: str, month: str = "") -> str:
    """도서관의 신착 도서 목록을 조회한다. month는 yyyy-mm 형식이고 비우면 이번 달이다."""
    try:
        return _dump(library_api.new_arrivals(lib_code, month or None))
    except library_api.LibraryAPIError as e:
        return f"조회 실패: {e}"


@tool
def find_nearby_available(isbn13: str, user_id: str = "sample") -> str:
    """사용자가 정한 기준점 반경 안의 도서관 중 이 책을 소장한 곳과 대출 가능 여부를 가까운 순으로 조회한다.
    주 이용 도서관에 없거나 대출 중일 때 근처 다른 도서관을 안내하는 데 쓴다."""
    profile = _load_profile(user_id)
    if profile is None:
        return f"프로필 없음: {user_id}"
    point = profile.get("home_point")
    if not point:
        return "기준점이 설정되지 않음: 선호 설정에서 지도로 기준점을 정해야 근처 도서관을 찾을 수 있음"
    radius = profile.get("nearby_radius_km", profile_store.DEFAULT_RADIUS_KM)
    try:
        return _dump(nearby.find_nearby_available(isbn13, point["lat"], point["lon"], radius))
    except library_store.LibraryListEmpty as e:  # 목록이 비었을 때는 오류 대신 안내 (갱신하지 않음, U-4)
        return str(e)
    except library_api.LibraryAPIError as e:
        return f"조회 실패: {e}"


@tool
def get_history(isbn13: str = "", user_id: str = "sample") -> str:
    """사용자에게 이미 알린 적이 있는지, 승인 요청을 거절했는지 등 지난 기록을 조회한다.
    isbn13을 주면 그 책의 알림 횟수·판단 기록·승인 요청, 관심 없음으로 거절했는지(dismissed),
    거절한 행동(rejected_actions, 이 책에 다시 제안하지 않음)과 읽은 책/찜한 책 여부를,
    비우면 최근 7일 결정별 건수와 최근 판단 10건을 돌려준다. 침묵·보류 판단의 근거로 쓴다."""
    try:
        if isbn13:
            profile = _load_profile(user_id) or {}
            listed = {name: any(b.get("isbn13") == isbn13 for b in profile.get(name, []))
                      for name in profile_store.BOOK_LISTS}
            data = {
                "isbn13": isbn13,
                "notification_count": history_store.notification_count(user_id, isbn13),
                "dismissed": history_store.book_dismissed(user_id, isbn13),  # 이 책 관심 없음
                "rejected_actions": history_store.rejected_actions(user_id, isbn13),  # 다시 제안하지 않을 행동
                "in_read_books": listed.get("read_books", False),
                "in_wishlist": listed.get("wishlist", False),
                "in_loans": listed.get("loans", False),
                "decisions": history_store.decisions_for_book(user_id, isbn13),
                "approvals": history_store.approvals_for_book(user_id, isbn13),
            }
        else:
            data = {
                "last_7_days": history_store.decision_counts(user_id, since_days=7),
                "recent_decisions": history_store.recent_decisions(user_id, limit=10),
            }
    except DatabaseNotConfigured:
        return "이력 없음: DB가 설정되지 않음"
    return _dump(data)


READ_TOOLS = [get_user_profile, check_book_availability, get_book_detail, get_new_arrivals,
              find_nearby_available, get_history]
