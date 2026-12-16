"""도서 검색 페이지: 책 이름으로 찾아 주 이용 도서관 전체의 소장·대출 가능 여부를 정리해 보여 준다.

검색 한 번(또는 '더 보기' 한 번)에 책 PAGE_SIZE권씩:
1. 제목 검색 (srchBooks) 1번 → ISBN
2. 책마다 '이 책을 가진 도서관'(libSrchByBook)을 주 이용 도서관이 있는 지역마다 1번 → 주 이용 도서관 중 소장한 곳.
   여기 없는 주 이용 도서관은 묻지 않고 '소장 안 함'
3. 소장한 곳에만 대출 가능 여부 (bookExist, 전날 기준)
지역을 모르는 도서관이나 2단계 조회가 실패한 지역의 도서관은 예전처럼 도서관마다 bookExist로 직접 묻는다.

한 책의 상태: 한 곳이라도 빌릴 수 있으면 '대출 가능', 소장한 곳이 모두 대출 중이면 '대출 중',
어디에도 없으면 '소장 안 함', 일부 도서관을 확인하지 못해 판단할 수 없으면 '확인 못 함'.
화면에는 '소장 안 함'인 책과 책마다 소장하지 않은 도서관은 보여 주지 않는다 (권수에서도 뺌).
확인한 책 전체를 sort_rows 순서(제목 일치 → 대출 가능 여부 → 전국 대출 건수 → 주 이용 도서관 순위)로 보여 준다.
"""

import html
from concurrent.futures import ThreadPoolExecutor

import streamlit as st

from nextbook import library_api, library_store, profile_store
from nextbook.ui import theme

DEFAULT_USER = "demo"
PAGE_SIZE = 30  # 한 번에(검색·더 보기) 확인하는 책 수. 정보나루가 전국 대출 많은 순으로 주므로 그 앞쪽부터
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
    return {"lib_code": lib["lib_code"], "lib_name": name, "has_book": has, "loan_available": bool(has and avail)}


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
            states.append({"lib_code": code, "lib_name": lib.get("lib_name") or code,
                           "has_book": False, "loan_available": False})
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


def _norm(text: str) -> str:
    return "".join(text.split()).lower()


def title_match(query: str, bookname: str) -> int:
    """제목이 검색어와 얼마나 맞는지 (작을수록 잘 맞음). 띄어쓰기·대소문자는 무시.
    본제목 = 앞의 괄호 말머리('(EBS 다큐프라임)')를 떼고 부제(':', '=' 뒤)를 뺀 것.
    0 본제목이 검색어와 같음 / 1 본제목이 검색어로 시작 / 2 본제목에 포함 / 3 부제 등 제목 어딘가에 포함 / 4 그 밖"""
    q, full = _norm(query), _norm(bookname)
    main = bookname.strip()
    while main.startswith("(") and ")" in main:
        main = main[main.index(")") + 1:].strip()
    for sep in (":", "="):
        main = main.split(sep)[0]
    main = _norm(main)
    if main == q:
        return 0
    if main.startswith(q):
        return 1
    if q in main:
        return 2
    return 3 if q in full else 4


def library_rank(row: dict) -> tuple[int, int]:
    """빌릴 수 있는(없으면 소장한) 도서관 중 가장 높은 우선순위, 그다음 그런 도서관이 많을수록 앞.
    row["libs"]는 주 이용 도서관 우선순위 순이다."""
    libs = row["libs"]
    good = [i for i, x in enumerate(libs) if x["loan_available"]] or [i for i, x in enumerate(libs) if x["has_book"]]
    return (good[0] if good else len(libs), -len(good))


def sort_rows(rows: list[dict], query: str) -> list[dict]:
    """정렬 순서: ① 제목이 맞는 정도 → ② 대출 가능·대출 중·확인 못 함 → ③ 전국 대출 건수 많은 순
    → ④ 앞 순위 주 이용 도서관에서 빌릴 수 있는 책, 빌릴 수 있는 도서관이 많은 책."""
    def key(r):
        try:
            loans = int(r["book"].get("loan_count") or 0)
        except ValueError:
            loans = 0
        return (title_match(query, r["book"].get("bookname") or ""), STATUS[r["status"]][1], -loans, library_rank(r))
    return sorted(rows, key=key)


# ---- 화면 ----
# 버튼 콜백은 할 일만 적어 두고(b_todo), 실제 조회는 화면을 그리는 중에 진행 표시와 함께 한다.

def _search() -> None:
    s = st.session_state
    query = s["b_q"].strip()
    s["b_rows"], s["b_error"], s["b_query"] = None, None, query
    s["b_todo"] = "search" if query else None


def _more() -> None:
    st.session_state["b_todo"] = "more"


def _run_todo() -> None:
    """검색: 첫 PAGE_SIZE권 / 더 보기: 다음 PAGE_SIZE권을 확인해 덧붙인다 (이미 본 책은 뺌)."""
    s = st.session_state
    todo = s.pop("b_todo", None)
    if not todo:
        return
    page = 1 if todo == "search" else s["b_page"] + 1
    seen = {r["book"]["isbn13"] for r in s["b_rows"] or []} if todo == "more" else set()
    try:
        with st.spinner(f"주 이용 도서관에서 책 {PAGE_SIZE}권을 확인하는 중입니다..."):
            result = search_page(s["b_query"], s["b_libraries"], page=page, skip_isbns=seen)
    except Exception as e:
        s["b_error"] = f"도서 검색 실패: {e}"
        return
    s["b_rows"] = (s["b_rows"] or []) + result["rows"] if todo == "more" else result["rows"]
    s["b_total"], s["b_page"] = result["total"], page


def _tag(status: str) -> str:
    """상태 글자. 색은 테마 변수(--nb-ok 대출 가능, --nb-busy 대출 중)로 base.css의 .nb-status-*가 정한다."""
    return f'<span class="nb-status nb-status-{status}">{STATUS[status][0]}</span>'


def _lib_link(lib: dict, homepages: dict[str, str]) -> str:
    name = html.escape(lib["lib_name"])
    url = homepages.get(lib.get("lib_code"))
    if not url:
        return name
    return f'<a class="nb-lib-link" href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">{name}</a>'


def _book_item(i: int, row: dict, homepages: dict[str, str]) -> None:
    b = row["book"]
    # 제목은 HTML로 그린다. 정보나루 제목 끝의 공백이 마크다운 '**…**'를 깨뜨려 별표가 그대로 보였음
    title = html.escape((b.get("bookname") or "제목 없음").strip())
    with st.container(border=True, key=f"b_book_{i}"):
        st.markdown(f"<strong>{title}</strong> {_tag(row['status'])}", unsafe_allow_html=True)
        meta = [html.escape(str(x).strip()) for x in (b.get("authors"), b.get("publisher"), b.get("publication_year")) if x]
        if meta:
            st.markdown(f'<span class="nb-book-meta">{" · ".join(meta)}</span>', unsafe_allow_html=True)
        avail = [x for x in row["libs"] if x["loan_available"]]  # 소장 안 한 도서관은 적지 않음
        on_loan = [x for x in row["libs"] if x["has_book"] and not x["loan_available"]]
        unknown = [x for x in row["libs"] if x["has_book"] is None]
        lines = []
        if avail:  # 대출 가능한 도서관은 홈페이지로 연결
            lines.append(f"{_tag('available')} {', '.join(_lib_link(x, homepages) for x in avail)}")
        if on_loan:
            lines.append(f"{_tag('on_loan')} {', '.join(html.escape(x['lib_name']) for x in on_loan)}")
        if unknown:
            lines.append(f"{_tag('unknown')} {', '.join(html.escape(x['lib_name']) for x in unknown)}")
        st.markdown("<br>".join(lines), unsafe_allow_html=True)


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
    _run_todo()
    if s.get("b_error"):
        st.error(s["b_error"])
    rows = s.get("b_rows")
    if rows is None:
        return
    if not rows:
        st.info("검색 결과가 없습니다.")
        return
    # 주 이용 도서관 어디에도 없는 책(소장 안 함)은 권수·목록 모두에서 뺀다
    visible = [r for r in rows if r["status"] != "not_held"]
    counts = summarize(visible)
    shown = [k for k in ("available", "on_loan", "unknown") if counts[k] or k != "unknown"]  # '확인 못 함'은 있을 때만
    for col, key in zip(st.columns(len(shown)), shown):
        with col.container(key=f"b_metric_{key}"):  # 권수 색도 상태 색으로 (base.css)
            st.metric(STATUS[key][0], f"{counts[key]}권")
    st.caption(f"제목이 맞는 책 {s['b_total']}권 중 전국 대출이 많은 {len(rows)}권을 주 이용 도서관에서 확인했습니다. "
               "제목이 잘 맞는 책부터 보여 줍니다.")
    if not visible:
        st.info(f"확인한 {len(rows)}권은 주 이용 도서관에 없습니다.")
    try:
        homepages = library_store.library_homepages([x["lib_code"] for x in libraries])
    except Exception:  # 홈페이지를 못 읽으면 링크 없이 이름만
        homepages = {}
    for i, row in enumerate(sort_rows(visible, s["b_query"])):
        _book_item(i, row, homepages)
    if s["b_page"] * PAGE_SIZE < s["b_total"]:
        st.button("더 보기", key="b_more", on_click=_more)
