"""도서 검색 페이지: 책 이름으로 찾아 주 이용 도서관 전체의 소장·대출 가능 여부를 정리해 보여 준다.

검색 한 번(또는 '더 보기' 한 번)에 책 PAGE_SIZE권씩:
1. 제목 검색 (srchBooks) 1번 → ISBN
2. 책마다 '이 책을 가진 도서관'(libSrchByBook)을 주 이용 도서관이 있는 지역마다 1번 → 주 이용 도서관 중 소장한 곳.
   여기 없는 주 이용 도서관은 묻지 않고 '소장 안 함'
3. 소장한 곳에만 대출 가능 여부 (bookExist, 전날 기준)
지역을 모르는 도서관이나 2단계 조회가 실패한 지역의 도서관은 예전처럼 도서관마다 bookExist로 직접 묻는다.

한 책의 상태: 한 곳이라도 빌릴 수 있으면 '대출 가능', 소장한 곳이 모두 대출 중이면 '대출 중',
어디에도 없으면 '소장 안 함', 일부 도서관을 확인하지 못해 판단할 수 없으면 '확인 못 함'.
"""

from concurrent.futures import ThreadPoolExecutor

import streamlit as st

from nextbook import library_api, library_store, profile_store
from nextbook.ui import theme

DEFAULT_USER = "demo"
PAGE_SIZE = 10  # 한 번에(검색·더 보기) 정리하는 책 수
WORKERS = 8
STATUS = {  # 상태 → (표시 이름, 정렬 순서)
    "available": ("대출 가능", 0),
    "on_loan": ("대출 중", 1),
    "unknown": ("확인 못 함", 2),
    "not_held": ("소장 안 함", 3),
}


def book_status(states: list[dict]) -> str:
    """도서관별 상태 목록으로 책 하나의 상태를 정한다."""
    if any(x["loan_available"] for x in states):
        return "available"
    if any(x["has_book"] for x in states):
        return "on_loan"
    if any(x["has_book"] is None for x in states):
        return "unknown"
    return "not_held"


def _ask(lib: dict, isbn: str) -> dict:
    """한 도서관에 소장·대출 가능 여부를 묻는다 (bookExist). 실패하면 '확인 못 함'(has_book None)."""
    name = lib.get("lib_name") or lib["lib_code"]
    try:
        r = library_api.book_exists(lib["lib_code"], isbn)
        has, avail = r["has_book"], r["loan_available"]
    except Exception:
        has, avail = None, None
    return {"lib_name": name, "has_book": has, "loan_available": bool(has and avail)}


def book_states(isbn: str, libs: list[dict], regions: dict[str, int]) -> list[dict]:
    """책 하나에 대해 주 이용 도서관(우선순위 순)마다 상태. 소장 도서관 목록으로 먼저 거르고 소장한 곳에만 묻는다."""
    holders: set[str] = set()
    checked_regions: set[int] = set()
    for region in sorted({regions[x["lib_code"]] for x in libs if x["lib_code"] in regions}):
        try:
            holders |= {str(h.get("libCode")) for h in library_api.libraries_holding_book(isbn, region)}
            checked_regions.add(region)
        except Exception:  # 이 지역은 도서관마다 직접 묻는다
            pass
    states = []
    for lib in libs:
        code = lib["lib_code"]
        if regions.get(code) in checked_regions and code not in holders:
            states.append({"lib_name": lib.get("lib_name") or code, "has_book": False, "loan_available": False})
        else:  # 소장한 곳, 또는 지역을 모르거나 소장 목록을 받지 못한 곳
            states.append(_ask(lib, isbn))
    return states


def search_page(title: str, libraries: list[dict], page: int = 1, skip_isbns: set[str] = frozenset()) -> dict:
    """제목 검색의 page쪽 책들을 주 이용 도서관 기준으로 정리한다.
    돌려주는 값: {"rows": [{"book", "status", "libs"}], "total": 검색된 전체 책 수, "page": page}"""
    found, total = library_api.search_books_page(title=title, page=page, page_size=PAGE_SIZE)
    books, seen = [], set(skip_isbns)
    for b in found:
        isbn = (b.get("isbn13") or "").strip()
        if isbn and isbn not in seen:
            seen.add(isbn)
            books.append(b)
    libs = sorted(libraries, key=lambda x: x.get("priority") or 99)
    try:
        regions = library_store.library_regions()
    except Exception:  # DB를 못 읽으면 모든 도서관에 직접 묻는다
        regions = {}
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        all_states = list(pool.map(lambda b: book_states(b["isbn13"], libs, regions), books))
    rows = [{"book": b, "status": book_status(st_), "libs": st_} for b, st_ in zip(books, all_states)]
    return {"rows": rows, "total": total, "page": page}


def summarize(rows: list[dict]) -> dict:
    """상태별 권수."""
    return {k: sum(r["status"] == k for r in rows) for k in STATUS}


def sort_rows(rows: list[dict]) -> list[dict]:
    """대출 가능 → 대출 중 → 확인 못 함 → 소장 안 함. 같은 상태 안에서는 검색 순서 그대로."""
    return sorted(rows, key=lambda r: STATUS[r["status"]][1])


# ---- 화면 ----

def _search() -> None:
    s = st.session_state
    query = s["b_q"].strip()
    s["b_rows"], s["b_error"], s["b_query"] = None, None, query
    if not query:
        return
    try:
        result = search_page(query, s["b_libraries"], page=1)
    except Exception as e:
        s["b_error"] = f"도서 검색 실패: {e}"
        return
    s["b_rows"], s["b_total"], s["b_page"] = result["rows"], result["total"], 1


def _more() -> None:
    """'더 보기': 다음 쪽 책들을 정리해 덧붙인다 (이미 본 책은 뺌)."""
    s = st.session_state
    seen = {r["book"]["isbn13"] for r in s["b_rows"]}
    try:
        result = search_page(s["b_query"], s["b_libraries"], page=s["b_page"] + 1, skip_isbns=seen)
    except Exception as e:
        s["b_error"] = f"도서 검색 실패: {e}"
        return
    s["b_rows"] = s["b_rows"] + result["rows"]
    s["b_page"] = result["page"]


def _book_item(i: int, row: dict) -> None:
    b = row["book"]
    with st.container(border=True, key=f"b_book_{i}"):
        st.markdown(f"**{b.get('bookname') or '제목 없음'}** — {STATUS[row['status']][0]}")
        meta = [x for x in (b.get("authors"), b.get("publisher"), b.get("publication_year")) if x]
        if meta:
            st.caption(" · ".join(meta))
        groups = (("대출 가능", [x for x in row["libs"] if x["loan_available"]]),
                  ("대출 중", [x for x in row["libs"] if x["has_book"] and not x["loan_available"]]),
                  ("소장 안 함", [x for x in row["libs"] if x["has_book"] is False]),
                  ("확인 못 함", [x for x in row["libs"] if x["has_book"] is None]))
        st.markdown("  \n".join(f"{name}: {', '.join(x['lib_name'] for x in libs)}"
                                for name, libs in groups if libs))


def render() -> None:
    s = st.session_state
    st.title("도서 검색")
    user_id = (s.get("s_base") or {}).get("user_id") or DEFAULT_USER
    try:
        profile = profile_store.load_profile(user_id)
    except Exception as e:
        st.error(f"프로필을 불러오지 못했습니다: {e}")
        return
    if profile is None:
        st.error(f"'{user_id}' 프로필이 없습니다.")
        return
    theme.use(profile.get("ui_theme"))
    libraries = profile.get("libraries") or []
    if not libraries:
        st.info("등록된 주 이용 도서관이 없습니다. '주 이용 도서관' 메뉴에서 먼저 등록하세요.")
        return
    s["b_libraries"] = libraries
    st.caption(f"주 이용 도서관 {len(libraries)}곳에서 찾습니다. 대출 가능 여부는 전날 기준입니다.")

    query_col, button_col = st.columns([4, 1], vertical_alignment="bottom")
    query_col.text_input("책 이름", key="b_q", placeholder="예: 데이터 분석", on_change=_search)
    button_col.button("검색", key="b_search", on_click=_search)
    if s.get("b_error"):
        st.error(s["b_error"])
    rows = s.get("b_rows")
    if rows is None:
        return
    if not rows:
        st.info("검색 결과가 없습니다.")
        return
    counts = summarize(rows)
    shown = [k for k in STATUS if counts[k] or k != "unknown"]  # '확인 못 함'은 있을 때만
    for col, key in zip(st.columns(len(shown)), shown):
        col.metric(STATUS[key][0], f"{counts[key]}권")
    st.caption(f"검색된 {s['b_total']}권 중 {len(rows)}권을 정리했습니다.")
    for i, row in enumerate(sort_rows(rows)):
        _book_item(i, row)
    if s["b_page"] * PAGE_SIZE < s["b_total"]:
        st.button("더 보기", key="b_more", on_click=_more)
