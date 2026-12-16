"""도서 검색 페이지: 책 이름으로 찾아 주 이용 도서관 전체의 소장·대출 가능 여부를 정리해 보여 준다.

- 책 찾기는 정보나루 도서 검색(srchBooks), 도서관별 상태는 소장여부·대출가능여부(bookExist, 전날 기준).
- 책 MAX_BOOKS권 × 주 이용 도서관 수만큼 bookExist를 부르므로 동시에 몇 개씩 부른다 (응답은 library_api가 캐시).
- 한 책의 상태: 한 곳이라도 빌릴 수 있으면 '대출 가능', 소장한 곳이 모두 대출 중이면 '대출 중',
  어디에도 없으면 '소장 안 함', 일부 도서관을 확인하지 못해 판단할 수 없으면 '확인 못 함'.
"""

from concurrent.futures import ThreadPoolExecutor

import streamlit as st

from nextbook import library_api, profile_store
from nextbook.ui import theme

DEFAULT_USER = "demo"
MAX_BOOKS = 10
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


def search_in_libraries(title: str, libraries: list[dict], max_books: int = MAX_BOOKS) -> dict:
    """책 이름으로 찾아 주 이용 도서관마다 소장·대출 가능 여부를 모은다.
    돌려주는 값: {"books": [{"book", "status", "libs": [{"lib_name", "has_book", "loan_available"}]}],
                 "counts": {상태: 권수}, "library_count": 도서관 수}"""
    found = library_api.search_books(title=title, page_size=max_books)
    books, seen = [], set()
    for b in found:
        isbn = (b.get("isbn13") or "").strip()
        if isbn and isbn not in seen:
            seen.add(isbn)
            books.append(b)
    libs = sorted(libraries, key=lambda x: x.get("priority") or 99)

    def check(pair):
        book, lib = pair
        try:
            r = library_api.book_exists(lib["lib_code"], book["isbn13"])
            has, avail = r["has_book"], r["loan_available"]
        except Exception:  # 한 도서관 조회 실패는 '확인 못 함'으로
            has, avail = None, None
        return {"lib_name": lib.get("lib_name") or lib["lib_code"], "has_book": has,
                "loan_available": bool(has and avail)}

    pairs = [(b, lib) for b in books for lib in libs]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        states = list(pool.map(check, pairs))
    rows = []
    for i, b in enumerate(books):
        mine = states[i * len(libs):(i + 1) * len(libs)]
        rows.append({"book": b, "status": book_status(mine), "libs": mine})
    rows.sort(key=lambda r: STATUS[r["status"]][1])  # 같은 상태 안에서는 검색 순서 그대로
    counts = {k: sum(r["status"] == k for r in rows) for k in STATUS}
    return {"books": rows, "counts": counts, "library_count": len(libs)}


# ---- 화면 ----

def _search() -> None:
    s = st.session_state
    query = s["b_q"].strip()
    s["b_result"], s["b_error"] = None, None
    if not query:
        return
    try:
        s["b_result"] = search_in_libraries(query, s["b_libraries"])
    except Exception as e:
        s["b_error"] = f"도서 검색 실패: {e}"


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
    result = s.get("b_result")
    if result is None:
        return
    if not result["books"]:
        st.info("검색 결과가 없습니다.")
        return
    counts = result["counts"]
    shown = [k for k in STATUS if counts[k] or k != "unknown"]  # '확인 못 함'은 있을 때만
    for col, key in zip(st.columns(len(shown)), shown):
        col.metric(STATUS[key][0], f"{counts[key]}권")
    for i, row in enumerate(result["books"]):
        _book_item(i, row)
