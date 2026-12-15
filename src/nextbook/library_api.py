"""도서관 정보나루 Open API 클라이언트와 응답 캐시.

API 명세는 정보나루 API 매뉴얼(v20260620)을 따른다.
- 키가 있으면 실제로 호출하고, 응답을 data/cache/<API명>/ 에 저장한다.
- 키가 없거나 호출에 실패하면 같은 요청의 캐시를 읽는다 (이벤트 재생, 심사자 재현용).
- DATA4LIBRARY_MODE=cache 로 두면 네트워크 없이 캐시만 쓴다.

이용 조건: bookImageURL(책표지)은 비영리 화면 표시에만 쓸 수 있고 AI 입력은 금지되어 있다.
그래서 응답을 정리할 때 bookImageURL을 기본으로 지운다.
"""

import hashlib
import json
import os
import time
from datetime import datetime
from typing import Any

import requests

from nextbook.config import CACHE_DIR, DATA4LIBRARY_API_KEY

BASE_URL = "http://data4library.kr/api"
TIMEOUT = 15
MODE = os.getenv("DATA4LIBRARY_MODE", "auto")  # auto | live | cache


class LibraryAPIError(RuntimeError):
    """API 오류이면서 쓸 수 있는 캐시도 없을 때."""


# ---------------------------------------------------------------- 호출과 캐시


def _cache_path(endpoint: str, params: dict[str, Any]):
    key = json.dumps(params, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return CACHE_DIR / endpoint / f"{digest}.json"


def _read_cache(endpoint: str, params: dict[str, Any]) -> dict | None:
    path = _cache_path(endpoint, params)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))["response"]


def _write_cache(endpoint: str, params: dict[str, Any], response: dict) -> None:
    path = _cache_path(endpoint, params)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "endpoint": endpoint,
        "params": params,  # 인증키는 넣지 않음
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "response": response,
    }
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


def call(endpoint: str, **params: Any) -> dict:
    """API를 호출해 JSON의 response 객체를 돌려준다. 실패하면 캐시로 대체한다."""
    params = {k: v for k, v in params.items() if v is not None and v != ""}

    if MODE != "cache" and DATA4LIBRARY_API_KEY:
        try:
            r = requests.get(
                f"{BASE_URL}/{endpoint}",
                params={**params, "authKey": DATA4LIBRARY_API_KEY, "format": "json"},
                timeout=TIMEOUT,
            )
            r.raise_for_status()
            response = r.json().get("response", {})
            if "error" in response:
                raise LibraryAPIError(
                    f"{endpoint}: {response.get('errCode', '')} {response['error']}"
                )
            _write_cache(endpoint, params, response)
            return response
        except (requests.RequestException, ValueError, LibraryAPIError) as e:
            cached = _read_cache(endpoint, params)
            if cached is not None:
                return cached
            raise LibraryAPIError(f"{endpoint} 호출 실패, 캐시 없음: {e}") from e

    cached = _read_cache(endpoint, params)
    if cached is None:
        reason = "캐시 모드" if MODE == "cache" else "인증키 없음"
        raise LibraryAPIError(f"{endpoint}: {reason}이고 이 요청의 캐시가 없음 {params}")
    return cached


# ---------------------------------------------------------------- 응답 정리


def _items(response: dict, list_key: str, item_key: str, keep_image: bool = False) -> list[dict]:
    """[{"doc": {...}}, ...] 형태를 [{...}, ...]로 펴고 책표지 URL을 지운다."""
    raw = response.get(list_key) or []
    if isinstance(raw, dict):  # 결과가 1건일 때 리스트가 아닐 수 있음
        raw = [raw]
    items = []
    for entry in raw:
        item = dict(entry.get(item_key, entry)) if isinstance(entry, dict) else {}
        if not keep_image:
            item.pop("bookImageURL", None)
        items.append(item)
    return items


def _yn(value: Any) -> bool | None:
    if value is None:
        return None
    return str(value).strip().upper() in ("Y", "TRUE", "1")


# ---------------------------------------------------------------- API별 함수


def search_libraries(region: int | None = None, dtl_region: int | None = None,
                     lib_code: str | None = None, page_size: int = 50) -> list[dict]:
    """정보공개 도서관 조회 (libSrch). 선호 설정의 '주 이용 도서관' 선택에 쓴다."""
    response = call("libSrch", region=region, dtl_region=dtl_region,
                    libCode=lib_code, pageNo=1, pageSize=page_size)
    return _items(response, "libs", "lib")


# 도서관 목록처럼 자주 바뀌지 않는 응답은 프로세스 안에서 하루 동안 재사용한다 (호출량 절약).
_MEMO: dict[tuple, tuple[float, Any]] = {}
MEMO_SECONDS = 24 * 60 * 60

# 광역 지역 코드 (API 매뉴얼 '20. 코드')
REGION_CODES = {
    11: "서울", 21: "부산", 22: "대구", 23: "인천", 24: "광주", 25: "대전", 26: "울산",
    29: "세종", 31: "경기", 32: "강원", 33: "충북", 34: "충남", 35: "전북", 36: "전남",
    37: "경북", 38: "경남", 39: "제주",
}


def _memo(key: tuple, compute):
    hit = _MEMO.get(key)
    if hit and time.monotonic() - hit[0] < MEMO_SECONDS:
        return hit[1]
    value = compute()
    _MEMO[key] = (time.monotonic(), value)
    return value


def _paged_libraries(page_size: int, **params: Any) -> list[dict]:
    libraries: list[dict] = []
    page = 1
    while True:
        response = call("libSrch", pageNo=page, pageSize=page_size, **params)
        batch = _items(response, "libs", "lib")
        libraries.extend(batch)
        total = int(response.get("numFound") or 0)
        if not batch or len(libraries) >= total:
            return libraries
        page += 1


def all_libraries(page_size: int = 1000) -> list[dict]:
    """정보공개 도서관 전체 목록. 페이지를 넘기며 모두 모은다 (위도·경도 포함)."""
    return _memo(("all_libraries", page_size), lambda: _paged_libraries(page_size))


def library_regions(page_size: int = 1000) -> dict[str, int]:
    """도서관 코드 → 광역 지역 코드. libSrch 응답에는 지역 코드가 없어 지역별로 조회해 만든다."""
    def build() -> dict[str, int]:
        mapping: dict[str, int] = {}
        for region in REGION_CODES:
            for lib in _paged_libraries(page_size, region=region):
                if lib.get("libCode"):
                    mapping[str(lib["libCode"])] = region
        return mapping
    return _memo(("library_regions", page_size), build)


def libraries_holding_book(isbn13: str, region: int, dtl_region: int | None = None,
                           page_size: int = 500) -> list[dict]:
    """도서 소장 도서관 조회 (libSrchByBook). 지역(region)은 필수다."""
    response = call("libSrchByBook", isbn=isbn13, region=region, dtl_region=dtl_region,
                    pageNo=1, pageSize=page_size)
    return _items(response, "libs", "lib")


def find_libraries_by_name(name: str, limit: int = 20) -> list[dict]:
    """도서관 이름(부분 일치)으로 전체 지역에서 검색한다. libSrch에는 이름 조건이 없어 전체 목록에서 거른다."""
    needle = name.replace(" ", "")
    if not needle:
        return []
    found = [lib for lib in all_libraries()
             if needle in str(lib.get("libName", "")).replace(" ", "")]
    return [{"lib_code": lib.get("libCode"), "lib_name": lib.get("libName"),
             "address": lib.get("address")} for lib in found[:limit]]


def new_arrivals(lib_code: str, month: str | None = None) -> list[dict]:
    """신착도서 조회 (newArrivalBook). month는 yyyy-mm, 없으면 이번 달."""
    response = call("newArrivalBook", libCode=lib_code, searchDt=month)
    return _items(response, "docs", "doc")


def items_by_reg_date(lib_code: str, start: str, end: str, kdc: str | None = None,
                      page_size: int = 100) -> list[dict]:
    """도서관별 장서 조회 (itemSrch), 등록일(yyyy-mm-dd) 범위로. 신착 API의 보조 수단."""
    response = call("itemSrch", libCode=lib_code, startDt=start, endDt=end,
                    kdc=kdc, pageNo=1, pageSize=page_size)
    return _items(response, "docs", "doc")


def book_exists(lib_code: str, isbn13: str) -> dict:
    """소장여부·대출가능여부 (bookExist). 대출 가능 여부는 조회일 전날 기준."""
    response = call("bookExist", libCode=lib_code, isbn13=isbn13)
    result = response.get("result", {})
    return {
        "lib_code": lib_code,
        "isbn13": isbn13,
        "has_book": _yn(result.get("hasBook")),
        "loan_available": _yn(result.get("loanAvailable")),
        "basis": "조회일 전날의 대출 상태",
    }


def book_detail(isbn13: str) -> dict:
    """도서 상세 조회 (srchDtlList). 주제분류와 책소개를 얻는다."""
    response = call("srchDtlList", isbn13=isbn13)
    detail = response.get("detail") or []
    if isinstance(detail, dict):
        detail = [detail]
    book = dict(detail[0].get("book", {})) if detail else {}
    book.pop("bookImageURL", None)
    return book


def search_books(title: str | None = None, author: str | None = None,
                 keyword: str | None = None, isbn13: str | None = None,
                 page_size: int = 10) -> list[dict]:
    """도서 검색 (srchBooks). 읽은 책·찜한 책 등록 시 ISBN을 찾는 데 쓴다."""
    response = call("srchBooks", title=title, author=author, keyword=keyword,
                    isbn13=isbn13, pageNo=1, pageSize=page_size)
    return _items(response, "docs", "doc")


def popular_loans(start: str | None = None, end: str | None = None,
                  region: int | None = None, kdc: str | None = None,
                  page_size: int = 20) -> list[dict]:
    """인기대출도서 조회 (loanItemSrch)."""
    response = call("loanItemSrch", startDt=start, endDt=end, region=region,
                    kdc=kdc, pageNo=1, pageSize=page_size)
    return _items(response, "docs", "doc")
