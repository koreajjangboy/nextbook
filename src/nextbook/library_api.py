"""도서관 정보나루 Open API 클라이언트와 응답 캐시.

API 명세는 정보나루 API 매뉴얼(v20260620)을 따른다.
- 응답은 data/cache/<API명>/ 에 저장하고, API별 유효 기간(CACHE_TTL) 안이면 다시 부르지 않는다.
  정보나루 데이터는 하루 한 번 갱신되고, 키는 서버 IP를 등록하지 않으면 하루 500건까지만 부를 수 있다.
- 키가 없거나 호출에 실패하면 같은 요청의 캐시를 읽는다 (이벤트 재생, 심사자 재현용).
- DATA4LIBRARY_MODE: auto(기본, 유효한 캐시 먼저) | live(항상 호출) | cache(네트워크 없이 캐시만)
- 전체 도서관 목록은 DB에 두고 월 1회 갱신한다 (library_store.py).

이용 조건: bookImageURL(책표지)은 비영리 화면 표시에만 쓸 수 있고 AI 입력은 금지되어 있다.
그래서 응답을 정리할 때 bookImageURL을 기본으로 지운다. 화면에 표지를 그리는 곳(도서 검색 책 카드)만
keep_image=True로 받고, 그 값은 화면 밖(에이전트·판단 모델·프로필 저장)으로 넘기지 않는다.
"""

import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta
from typing import Any, Callable

import requests

from nextbook.config import CACHE_DIR, DATA4LIBRARY_API_KEY, EXAMPLE_CACHE_DIR, arrival_max_pages

BASE_URL = "http://data4library.kr/api"
TIMEOUT = 15
MODE = os.getenv("DATA4LIBRARY_MODE", "auto")  # auto | live | cache


class LibraryAPIError(RuntimeError):
    """API 오류이면서 쓸 수 있는 캐시도 없을 때."""


# ---------------------------------------------------------------- 호출과 캐시


def _cache_path(endpoint: str, params: dict[str, Any], root=None):
    key = json.dumps(params, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return (root or CACHE_DIR) / endpoint / f"{digest}.json"


def _read_record(endpoint: str, params: dict[str, Any]) -> dict | None:
    path = _cache_path(endpoint, params)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _read_cache(endpoint: str, params: dict[str, Any]) -> dict | None:
    """호출하지 못할 때 쓰는 캐시. 실행 중 캐시가 없으면 커밋된 예시 캐시(시연·재현용)를 읽는다."""
    record = _read_record(endpoint, params)
    if record is None:
        path = _cache_path(endpoint, params, EXAMPLE_CACHE_DIR)
        if path.exists():
            record = json.loads(path.read_text(encoding="utf-8"))
    return record["response"] if record else None


# 캐시를 다시 부르지 않고 쓰는 기간. "day"는 같은 날짜(정보나루는 하루 한 번 갱신)까지.
DAY = "day"
CACHE_TTL: dict[str, str | timedelta] = {
    "bookExist": DAY,           # 소장·대출 가능 여부 (전날 기준)
    "newArrivalBook": DAY,      # 신착 도서
    "libSrchByBook": DAY,       # 이 책을 소장한 도서관
    "itemSrch": DAY,            # 도서관별 장서
    "loanItemSrch": DAY,        # 인기대출
    "srchDtlList": timedelta(days=30),  # 도서 상세는 거의 바뀌지 않음
    "srchBooks": timedelta(days=7),
    "libSrch": timedelta(days=30),      # 도서관 목록 (DB 갱신과 같은 주기)
}


def _is_fresh(endpoint: str, record: dict) -> bool:
    ttl = CACHE_TTL.get(endpoint)
    if ttl is None:
        return False
    fetched = datetime.fromisoformat(record["fetched_at"])
    if ttl == DAY:
        return fetched.date() == datetime.now().date()
    return datetime.now() - fetched < ttl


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


RETRY_WAITS = (1, 3)  # 빈 응답이면 이만큼(초) 기다렸다 다시 요청


def _fetch(endpoint: str, params: dict[str, Any]) -> dict:
    """실제로 호출한다. 정보나루는 큰 페이지 요청에 HTTP 200과 빈 본문을 돌려줄 때가 있어 다시 시도한다."""
    for wait in (*RETRY_WAITS, None):
        r = requests.get(
            f"{BASE_URL}/{endpoint}",
            params={**params, "authKey": DATA4LIBRARY_API_KEY, "format": "json"},
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        if r.text.strip():
            break
        if wait is None:
            raise LibraryAPIError(f"{endpoint}: 빈 응답 ({len(RETRY_WAITS) + 1}번 시도)")
        time.sleep(wait)
    response = r.json().get("response", {})
    if "error" in response:
        raise LibraryAPIError(f"{endpoint}: {response.get('errCode', '')} {response['error']}")
    return response


def call(endpoint: str, force: bool = False, **params: Any) -> dict:
    """JSON의 response 객체를 돌려준다. 유효한 캐시가 있으면 쓰고, 없으면 호출한다.
    force=True이거나 MODE=live이면 캐시가 있어도 호출한다. 호출에 실패하면 캐시로 대체한다."""
    params = {k: v for k, v in params.items() if v is not None and v != ""}

    if MODE == "auto" and not force:
        record = _read_record(endpoint, params)
        if record and _is_fresh(endpoint, record):
            return record["response"]

    if MODE != "cache" and DATA4LIBRARY_API_KEY:
        try:
            response = _fetch(endpoint, params)
            _write_cache(endpoint, params, response)
            return response
        except (requests.RequestException, ValueError, LibraryAPIError) as e:
            cached = _read_cache(endpoint, params)
            if cached is not None:
                # 실패를 숨기지 않는다: 캐시로 대신 답했다는 사실을 남긴다
                print(f"[정보나루] {endpoint} 호출 실패, 캐시로 대신 답함: {e}", file=sys.stderr)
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


# 광역 지역 코드 (API 매뉴얼 '20. 코드')
REGION_CODES = {
    11: "서울", 21: "부산", 22: "대구", 23: "인천", 24: "광주", 25: "대전", 26: "울산",
    29: "세종", 31: "경기", 32: "강원", 33: "충북", 34: "충남", 35: "전북", 36: "전남",
    37: "경북", 38: "경남", 39: "제주",
}


# 정보나루는 큰 페이지를 요청하면 빈 응답을 자주 돌려준다(500건 이상은 거의 매번, 100건도 일부 구간).
# 그래서 100건씩 받고, 그래도 빈 응답인 페이지는 10건 단위로 한 번만 나눠 다시 받는다.
# 더 잘게 나누지 않는다: 계속 실패하는 구간에서 호출이 수백 번으로 늘어나지 않게 (하루 호출 한도).
PAGE_SIZE = 100
SPLIT_SIZE = 10


def _library_page(endpoint: str, page: int, size: int, params: dict,
                  how: dict | None = None) -> tuple[list[dict], int]:
    """한 페이지를 받는다. 실패하면 SPLIT_SIZE 페이지로 나눠 받는다. (목록, 전체 건수)"""
    try:
        response = call(endpoint, pageNo=page, pageSize=size, **params, **(how or {}))
        return _items(response, "libs", "lib"), int(response.get("numFound") or 0)
    except LibraryAPIError:
        if size <= SPLIT_SIZE:
            raise
    per = size // SPLIT_SIZE
    parts, total = [], None
    for k in range(per):
        batch, total = _library_page(endpoint, (page - 1) * per + k + 1, SPLIT_SIZE, params, how)
        parts.extend(batch)
        if (page - 1) * size + (k + 1) * SPLIT_SIZE >= total:
            break
    return parts, total


def _paged_libraries(page_size: int, endpoint: str = "libSrch", how: dict | None = None,
                     **params: Any) -> list[dict]:
    """페이지를 넘기며 모두 모은다. 한 구간이라도 받지 못하면 LibraryAPIError (일부만 돌려주지 않음)."""
    libraries: list[dict] = []
    page = 1
    while True:
        batch, total = _library_page(endpoint, page, page_size, params, how)
        libraries.extend(batch)
        if page * page_size >= total:
            return libraries
        page += 1


def library_list(force: bool = False) -> list[dict]:
    """정보공개 도서관 전국 목록 (위도·경도 포함). DB 갱신(library_store.sync)에서 쓴다.
    지역별 조회(region)는 빈 응답이 더 잦아서 쓰지 않는다. 지역은 주소로 정한다."""
    return _paged_libraries(PAGE_SIZE, how={"force": force})


def libraries_holding_book(isbn13: str, region: int, dtl_region: int | None = None,
                           page_size: int = PAGE_SIZE) -> list[dict]:
    """도서 소장 도서관 조회 (libSrchByBook). 지역(region)은 필수다."""
    return _paged_libraries(page_size, "libSrchByBook", isbn=isbn13, region=region, dtl_region=dtl_region)


# newArrivalBook은 pageSize를 무시하고 한 번에 10건만 준다 (12/16 확인, pageNo는 동작).
# 한 달 신착이 수백 건이라 다 받으면 도서관 하나에 수십 번 호출하게 된다.
# 등록일 최신순으로 오므로 필요한 만큼만(since 날짜까지, 또는 이미 본 책까지), 최대 max_pages쪽까지만 받는다.
ARRIVAL_PAGE_SIZE = 10


def new_arrivals(lib_code: str, month: str | None = None, since: str | None = None,
                 max_pages: int | None = None,
                 stop_at: Callable[[dict], bool] | None = None) -> list[dict]:
    """신착도서 조회 (newArrivalBook). month는 yyyy-mm, 없으면 이번 달. 최신순으로 돌려준다.
    - since(yyyy-mm-dd): 그날 이후 등록된 책만
    - stop_at(book): 참이 되는 책(예: 이미 본 책)이 나오면 그 책부터는 버리고 멈춘다
    - max_pages: 최대 쪽수, 없으면 설정값(config.arrival_max_pages)
    한 쪽이라도 받지 못하면 LibraryAPIError (일부만 돌려주지 않음).
    신착 정보를 제공하지 않는 도서관은 정보나루가 libCodeErr를 돌려준다 (LibraryAPIError)."""
    books: list[dict] = []
    for page in range(1, (max_pages or arrival_max_pages()) + 1):
        response = call("newArrivalBook", libCode=lib_code, searchDt=month,
                        pageNo=page, pageSize=ARRIVAL_PAGE_SIZE)
        batch = _items(response, "docs", "doc")
        stopped = False
        for b in batch:
            if stop_at and stop_at(b):
                stopped = True
                break
            if not since or str(b.get("reg_date", "")) >= since:
                books.append(b)
        reached_since = since and any(str(b.get("reg_date", "")) < since for b in batch)
        if stopped or reached_since or not batch \
                or page * ARRIVAL_PAGE_SIZE >= int(response.get("numFound") or 0):
            break
    return books


NO_ARRIVAL_ERRORS = ("libCodeErr", "libTypeErr")  # 신착 정보를 주지 않는 도서관에 정보나루가 돌려주는 오류


def _has_cached_arrivals(lib_code: str) -> bool:
    """이 도서관의 신착 응답이 캐시(실행 중 캐시·예시 캐시, 날짜·달·쪽 상관없이)에 있는지.
    오류 응답은 캐시에 쓰지 않으므로, 있으면 신착 정보를 주는 도서관이다."""
    for root in (CACHE_DIR, EXAMPLE_CACHE_DIR):
        for path in (root / "newArrivalBook").glob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if str(record.get("params", {}).get("libCode")) == str(lib_code):
                return True
    return False


def arrival_support(lib_code: str) -> tuple[bool | None, str]:
    """이 도서관이 신착 정보를 주는지 확인한다. (결과, 근거)
    - (True, 'cache'): 저장된 신착 응답이 있음 (호출 안 함)
    - (True, 'response'): 신착 첫 쪽을 1번 받아 봄 (new_arrivals 첫 쪽과 같은 요청이라 당일 캐시를 함께 씀)
    - (False, 'libCodeErr' 또는 'libTypeErr'): 신착 정보 없음
    - (None, 이유): 캐시 모드·키 없음·조회 실패 → 확인 못 함"""
    if _has_cached_arrivals(lib_code):
        return True, "cache"
    if MODE == "cache" or not DATA4LIBRARY_API_KEY:
        return None, "캐시 모드" if MODE == "cache" else "인증키 없음"
    try:
        call("newArrivalBook", libCode=lib_code, pageNo=1, pageSize=ARRIVAL_PAGE_SIZE)
        return True, "response"
    except LibraryAPIError as e:
        code = next((c for c in NO_ARRIVAL_ERRORS if c in str(e)), None)
        return (False, code) if code else (None, str(e))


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


def cover_url(isbn13: str) -> str:
    """책표지 주소(bookImageURL). 화면 표시 전용: 저장·AI 입력·다른 모듈로 넘기지 않는다 (이용 조건, 맨 위 설명).
    도서 상세(book_detail)와 같은 요청(srchDtlList)이라 캐시를 함께 쓴다. 표지가 없으면 빈 문자열."""
    response = call("srchDtlList", isbn13=isbn13)
    detail = response.get("detail") or []
    if isinstance(detail, dict):
        detail = [detail]
    book = detail[0].get("book", {}) if detail else {}
    return str(book.get("bookImageURL") or "").strip()


def search_books(title: str | None = None, author: str | None = None,
                 keyword: str | None = None, isbn13: str | None = None,
                 page_size: int = 10) -> list[dict]:
    """도서 검색 (srchBooks). 읽은 책·찜한 책 등록 시 ISBN을 찾는 데 쓴다."""
    return search_books_page(title=title, author=author, keyword=keyword, isbn13=isbn13,
                             page=1, page_size=page_size)[0]


def search_books_page(title: str | None = None, author: str | None = None,
                      keyword: str | None = None, isbn13: str | None = None,
                      page: int = 1, page_size: int = 10,
                      keep_image: bool = False) -> tuple[list[dict], int]:
    """도서 검색 (srchBooks)의 한 페이지. (책 목록, 전체 건수). 도서 검색 페이지의 '더 보기'에 쓴다.
    keep_image=True면 책표지 URL(bookImageURL)을 남긴다. 화면 표시 전용 (이용 조건, 맨 위 설명)."""
    response = call("srchBooks", title=title, author=author, keyword=keyword,
                    isbn13=isbn13, pageNo=page, pageSize=page_size)
    return _items(response, "docs", "doc", keep_image=keep_image), int(response.get("numFound") or 0)


def popular_loans(start: str | None = None, end: str | None = None,
                  region: int | None = None, kdc: str | None = None,
                  page_size: int = 20) -> list[dict]:
    """인기대출도서 조회 (loanItemSrch)."""
    response = call("loanItemSrch", startDt=start, endDt=end, region=region,
                    kdc=kdc, pageNo=1, pageSize=page_size)
    return _items(response, "docs", "doc")
