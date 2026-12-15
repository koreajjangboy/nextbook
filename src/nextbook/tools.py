"""에이전트가 쓰는 읽기 도구."""

import json

from langchain_core.tools import tool

from nextbook import library_api, nearby, profile_store
from nextbook.config import PROFILE_DIR
from nextbook.db import DatabaseNotConfigured


def _dump(data) -> str:
    return json.dumps(data, ensure_ascii=False)


def _load_profile(user_id: str) -> dict | None:
    try:
        return profile_store.load_profile(user_id)
    except DatabaseNotConfigured:
        # DB 없이 돌릴 때(재현·테스트)는 초기 데이터 파일을 그대로 읽는다.
        path = PROFILE_DIR / f"{user_id}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


@tool
def get_user_profile(user_id: str = "sample") -> str:
    """사용자의 선호 프로필(주 이용 도서관, 선호 주제, 제외 조건, 독서 목표, 알림 강도, 읽은 책/찜한 책)을 읽는다."""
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
    except library_api.LibraryAPIError as e:
        return f"조회 실패: {e}"


READ_TOOLS = [get_user_profile, check_book_availability, get_book_detail, get_new_arrivals,
              find_nearby_available]
