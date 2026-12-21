"""도서 검색 페이지: 책 이름으로 찾아 주 이용 도서관 전체의 소장·대출 가능 여부를 정리해 보여 준다.
화면 부분 호칭(CONCEPT.md 3장 ③): 책 한 권의 칸 = 책 카드(_book_item), 그 안의 제목 줄·상태 도장(_tag)·서지 줄·도서관 줄,
결과 맨 위 상태별 권수 = 권수 요약, 책 카드 왼쪽의 표지 그림 = 책 표지(_cover).
책 표지는 정보나루 bookImageURL(알라딘 표지 그림 주소)을 화면에만 건다. 이용 조건상 AI 입력은 금지라
검색 결과에만 남기고(search_books_page keep_image), 즐겨찾기 저장(_toggle_fav)·다른 모듈로는 넘기지 않는다.
(예외: 책 카드를 눌러 가는 도서 정보 페이지(ui/book_info)에는 화면에 그리도록 session_state bk_book으로 넘긴다.)
책 카드의 표지·제목을 누르면 도서 정보 페이지(?isbn=…)로 가고, 그 페이지의 '뒤로'로 온 화면에 그대로 돌아온다.
'선호 도서 검색' 버튼은 선호 설정의 관심 키워드마다 제목 검색해 같은 방식으로 정리한다 (제외 조건·읽은 책은 뺌).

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
import zlib
from concurrent.futures import ThreadPoolExecutor

import streamlit as st

from nextbook import library_api, library_store, prefilter, profile_store
from nextbook.names import short_library_name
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
    name = short_library_name(lib.get("lib_name")) or lib["lib_code"]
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
            states.append({"lib_code": code, "lib_name": short_library_name(lib.get("lib_name")) or code,
                           "has_book": False, "loan_available": False})
        else:  # 소장한 곳, 또는 지역을 모르거나 소장 목록을 받지 못한 곳
            states.append(_ask(lib, isbn))
    return states


def _loans(book: dict) -> int:
    try:
        return int(book.get("loan_count") or 0)
    except ValueError:
        return 0


def _fetch(query: str | list[str], page: int) -> tuple[list[dict], int, bool]:
    """검색어(제목) 또는 선호 키워드 목록으로 page쪽 책을 받는다. (책, 전체 수, 다음 쪽 있음)
    선호 키워드는 키워드마다 PAGE_SIZE를 나눠 제목 검색으로 받고, 전국 대출 많은 순으로 합친다.
    (정보나루 keyword 검색은 '데이터'에 소설 등 제목과 무관한 책까지 섞여 나와 제목 검색을 쓴다. 12/16 실제 확인)"""
    if isinstance(query, str):
        found, total = library_api.search_books_page(title=query, page=page, page_size=PAGE_SIZE,
                                                     keep_image=True)
        return found, total, page * PAGE_SIZE < total
    per = max(1, -(-PAGE_SIZE // len(query)))
    found, total, more = [], 0, False
    for kw in query:
        books, n = library_api.search_books_page(title=kw, page=page, page_size=per, keep_image=True)
        found += books
        total += n
        more = more or page * per < n
    return sorted(found, key=lambda b: -_loans(b)), total, more


def search_page(query: str | list[str], libraries: list[dict], page: int = 1,
                skip_isbns: set[str] = frozenset(), profile: dict | None = None) -> dict:
    """제목 검색(query가 글자) 또는 선호 도서 검색(query가 관심 키워드 목록)의 page쪽 책들을
    주 이용 도서관 기준으로 정리한다. profile을 주면 제외 조건에 걸린 책과 이미 읽은 책은 뺀다.
    돌려주는 값: {"rows": [{"book", "status", "libs"}], "total": 검색된 전체 책 수, "page": page, "more": 다음 쪽 있음}"""
    found, total, more = _fetch(query, page)
    exclude = (profile or {}).get("exclude") or {}
    read = {b.get("isbn13") for b in (profile or {}).get("read_books", [])}
    books, seen = [], set(skip_isbns) | read
    for b in found:
        isbn = (b.get("isbn13") or "").strip()
        if isbn and isbn not in seen and not (profile and prefilter.excluded(b, exclude)):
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
    return {"rows": rows, "total": total, "page": page, "more": more}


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


def sort_rows(rows: list[dict], query: str | list[str]) -> list[dict]:
    """정렬 순서: ① 제목이 맞는 정도 → ② 대출 가능·대출 중·확인 못 함 → ③ 전국 대출 건수 많은 순
    → ④ 앞 순위 주 이용 도서관에서 빌릴 수 있는 책, 빌릴 수 있는 도서관이 많은 책.
    선호 도서 검색(키워드 목록)이면 ①은 가장 잘 맞는 키워드 기준."""
    queries = [query] if isinstance(query, str) else query

    def key(r):
        name = r["book"].get("bookname") or ""
        match = min(title_match(q, name) for q in queries)
        return (match, STATUS[r["status"]][1], -_loans(r["book"]), library_rank(r))
    return sorted(rows, key=key)


# ---- 화면 ----
# 버튼 콜백은 할 일만 적어 두고(b_todo), 실제 조회는 화면을 그리는 중에 진행 표시와 함께 한다.

# 이 페이지의 입력·버튼 콜백은 b_act를 남긴다. b_act 없이 다시 그려지면(메뉴의 '도서 검색'을 다시 누름,
# 다른 메뉴에서 돌아옴) 초기 화면으로. 검색 중에 누르면 진행 중인 조회가 끝나는 대로 결과를 버리고 초기 화면.

def _search() -> None:
    s = st.session_state
    query = s["b_q"].strip()
    s["b_rows"], s["b_error"], s["b_query"] = None, None, query
    s["b_todo"] = "search" if query else None
    s["b_act"] = True


def _search_prefs() -> None:
    """'선호 도서 검색': 선호 설정의 관심 키워드로 같은 방식으로 찾는다 (제외 조건·읽은 책은 뺌)."""
    s = st.session_state
    keywords = [k for k in ((s["b_profile"].get("interests") or {}).get("keywords") or []) if k.strip()]
    s["b_q"] = ""
    s["b_rows"], s["b_query"], s["b_act"] = None, keywords, True
    s["b_error"] = None if keywords else "선호 설정에 관심 키워드가 없습니다. '선호 설정' 메뉴에서 키워드를 넣어 주세요."
    s["b_todo"] = "search" if keywords else None


def _more() -> None:
    st.session_state["b_todo"] = "more"
    st.session_state["b_act"] = True


def _reset() -> None:
    s = st.session_state
    s["b_q"] = ""
    for key in ("b_rows", "b_error", "b_todo", "b_query", "b_total", "b_page", "b_has_more"):
        s.pop(key, None)


def _run_todo() -> None:
    """검색: 첫 PAGE_SIZE권 / 더 보기: 다음 PAGE_SIZE권을 확인해 덧붙인다 (이미 본 책은 뺌)."""
    s = st.session_state
    todo = s.pop("b_todo", None)
    if not todo:
        return
    page = 1 if todo == "search" else s["b_page"] + 1
    seen = {r["book"]["isbn13"] for r in s["b_rows"] or []} if todo == "more" else set()
    try:
        with st.spinner("주 이용 도서관에서 찾고 있습니다..."):
            prefs = s["b_profile"] if isinstance(s["b_query"], list) else None  # 선호 도서 검색만 제외 조건 적용
            result = search_page(s["b_query"], s["b_libraries"], page=page, skip_isbns=seen, profile=prefs)
    except Exception as e:
        s["b_error"] = f"도서 검색 실패: {e}"
        return
    s["b_rows"] = (s["b_rows"] or []) + result["rows"] if todo == "more" else result["rows"]
    s["b_total"], s["b_page"], s["b_has_more"] = result["total"], page, result["more"]


def _tag(status: str) -> str:
    """상태 글자. 색은 테마 변수(--nb-ok 대출 가능, --nb-busy 대출 중)로 base.css의 .nb-status-*가 정한다."""
    return f'<span class="nb-status nb-status-{status}">{STATUS[status][0]}</span>'


def _lib_link(lib: dict, homepages: dict[str, str]) -> str:
    name = html.escape(lib["lib_name"])
    url = homepages.get(lib.get("lib_code"))
    if not url:
        return name
    return f'<a class="nb-lib-link" href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">{name}</a>'


# ---- 즐겨찾기 (프로필의 wishlist = 찜한 책. 찜한 책 대출 가능 알림도 이 목록을 본다) ----

def favorite_isbns(profile: dict) -> set[str]:
    return {b.get("isbn13") for b in profile.get("wishlist", []) if b.get("isbn13")}


def _toggle_fav(book: dict, on: bool, act_key: str) -> None:
    """즐겨찾기 버튼 콜백: 프로필 wishlist에 넣거나 뺀다. 선호 설정 화면이 들고 있는 프로필(s_base)도 맞춰 둔다
    (그대로 두면 그 화면에서 '저장'할 때 예전 목록으로 덮어씀)."""
    s = st.session_state
    user_id = s["b_profile"]["user_id"]
    try:
        if on:
            entry = {"isbn13": book["isbn13"], "title": (book.get("bookname") or "").strip(),
                     "authors": book.get("authors"), "publisher": book.get("publisher"),
                     "publication_year": book.get("publication_year"), "added_on": theme.kst_today().isoformat()}
            profile = profile_store.add_book(user_id, "wishlist", {k: v for k, v in entry.items() if v})
        else:
            profile = profile_store.remove_book(user_id, "wishlist", book["isbn13"])
    except Exception as e:
        s["b_error"] = f"즐겨찾기 저장 실패: {e}"
        return
    s["b_profile"] = profile
    if (s.get("s_base") or {}).get("user_id") == user_id:
        s["s_base"] = {**s["s_base"], "wishlist": profile["wishlist"]}
    s[act_key] = True


def short_title(title: str) -> str:
    """표지·표지 격자에 쓰는 짧은 제목: 부제(' :' 또는 ':' 뒤)를 뗀다. '소년이 온다 :한강 장편소설' → '소년이 온다'.
    제목 전체는 책 찾기 줄·도서 정보에 그대로 보인다."""
    head = (title or "").split(":", 1)[0].strip()
    return head or (title or "").strip()


def cover_for(isbn: str | None) -> str:
    """화면에 그릴 책표지 주소 (도서 상세 srchDtlList, 30일 캐시). 세션에 ISBN마다 한 번만 묻고, 실패하면 빈 값(→ 테마 빈 표지).
    표지 주소는 이용 조건상 화면 표시에만 쓴다: 즐겨찾기 저장·판단 기록·에이전트로 넘기지 않는다."""
    if not isbn:
        return ""
    store = st.session_state.setdefault("nb_covers", {})
    if isbn not in store:
        try:
            store[isbn] = library_api.cover_url(isbn)
        except Exception:
            store[isbn] = ""
    return store[isbn]


def _cover(book: dict) -> str:
    """책 표지 HTML. 표지 주소가 없으면 테마 표지 색(--nb-cover)에 제목을 적은 빈 표지 (base.css .nb-book-cover)."""
    url = (book.get("bookImageURL") or "").strip()
    if url.startswith("http://"):  # 알라딘은 https도 주므로 섞인 콘텐츠 경고를 피한다
        url = "https://" + url[len("http://"):]
    if url.startswith("https://"):
        return (f'<img class="nb-book-cover" src="{html.escape(url, quote=True)}" alt="" '
                'loading="lazy" referrerpolicy="no-referrer">')
    raw = short_title(book.get("bookname") or "")
    variant = zlib.crc32(raw.encode("utf-8")) % 4  # 같은 책은 늘 같은 가죽 (base.css .nb-cover-v0~3)
    return (f'<div class="nb-book-cover nb-book-cover-none nb-cover-v{variant}" aria-hidden="true">'
            f'<span>{html.escape(raw)}</span></div>')


# ---- 책 카드 → 도서 정보 페이지 (U-11) ----
# 표지·제목 위에 투명한 버튼(키 b_open_<cover|title>_<i>, base.css [class*="st-key-b_link_"])을 겹쳐 누르면
# 온 화면(bk_from: search/favorites)과 책 정보(bk_book, 검색 결과면 표지 주소 포함)를 남기고 도서 정보 페이지로.
# 페이지 이동은 콜백에서 할 수 없어(st.switch_page는 콜백 안에서 동작 안 함) 할 일(bk_goto)만 적고
# 다음 실행의 맨 앞(_goto_book)에서 옮긴다. 돌아올 때는 도서 정보 페이지가 bk_back을 남긴다.
# 이 카드에서 이미 확인한 주 이용 도서관별 상태(row["libs"])도 bk_states에 남겨, 도서 정보 페이지가 다시 묻지 않게 한다.
BOOK_PAGE = "book_page.py"
BOOK_FIELDS = ("isbn13", "bookname", "authors", "publisher", "publication_year", "bookImageURL")


def states_key(isbn: str, libs: list[dict]) -> str:
    """도서관별 상태(book_states 결과)를 세션에 남길 때의 키: 날짜(KST, 정보나루는 하루 한 번 갱신) + ISBN +
    주 이용 도서관 코드(우선순위 순). 주 이용 도서관을 바꾸거나 날짜가 바뀌면 다시 묻는다."""
    return f"{theme.kst_today().isoformat()}|{isbn}|{','.join(str(x['lib_code']) for x in libs)}"


def _open_book(book: dict, origin: str, libs: list[dict] | None = None) -> None:
    """책 카드의 표지·제목 버튼 콜백. libs: 이 카드의 도서관별 상태 (주 이용 도서관 우선순위 순)."""
    s = st.session_state
    s["bk_book"] = {k: book[k] for k in BOOK_FIELDS if book.get(k)}
    s["bk_from"] = origin
    s["bk_goto"] = book["isbn13"]
    if libs:
        s.setdefault("bk_states", {})[states_key(book["isbn13"], libs)] = libs


def _goto_book() -> None:
    """책 카드를 눌렀으면 도서 정보 페이지로 (?isbn=…). 화면을 그리기 전에 부른다."""
    isbn = st.session_state.pop("bk_goto", None)
    if isbn:
        st.switch_page(BOOK_PAGE, query_params={"isbn": isbn})


def _came_back(origin: str) -> bool:
    """도서 정보 페이지의 '뒤로'로 이 화면에 돌아왔는가 (bk_back을 지움)."""
    s = st.session_state
    if s.get("bk_back") == origin:
        s.pop("bk_back")
        return True
    return False


def _link(kind: str, i: int, inner: str, row: dict, act_key: str) -> None:
    """inner(HTML) 위에 투명한 '도서 정보' 버튼을 겹쳐 누를 수 있게 한다."""
    book = row["book"]
    origin = "favorites" if act_key == "f_act" else "search"
    with st.container(key=f"b_link_{kind}_{i}"):
        st.markdown(inner, unsafe_allow_html=True)
        st.button(f"{(book.get('bookname') or '').strip()} 도서 정보", key=f"b_open_{kind}_{i}",
                  on_click=_open_book, args=(book, origin, row.get("libs")), help="도서 정보 보기")


def _book_item(i: int, row: dict, homepages: dict[str, str], favorites: set[str] | None = None,
               act_key: str = "b_act") -> None:
    """책 줄 (v7 디자인): 왼쪽 표지 · 가운데 제목/서지/도서관별 상태 · 오른쪽 책갈피(즐겨찾기, favorites를 줄 때).
    검색 결과 책(bookImageURL 항목이 있음, 값이 비어도)이면 표지를 그린다. 표지나 제목을 누르면 도서 정보 페이지로."""
    b = row["book"]
    # 줄 전체의 상태 키(st-key-b_book_<상태>_)는 그대로 (base.css·검사)
    with st.container(border=True, key=f"b_book_{row['status']}_{i}"):
        has_cover = "bookImageURL" in b
        widths = ([0.2] if has_cover else []) + [1] + ([0.14] if favorites is not None else [])
        cols = st.columns(widths, vertical_alignment="top")
        if has_cover:
            with cols[0]:
                _link("cover", i, _cover(b), row, act_key)
        with cols[1 if has_cover else 0]:
            _book_body(i, row, homepages, act_key)
        if favorites is not None:
            on = b["isbn13"] in favorites
            cols[-1].button("즐겨찾기 해제" if on else "즐겨찾기", key=f"b_fav_{'on' if on else 'off'}_{b['isbn13']}",
                            on_click=_toggle_fav, args=(b, not on, act_key),
                            help="내 책장에서 빼기" if on else "내 책장에 담기")


def _book_body(i: int, row: dict, homepages: dict[str, str], act_key: str) -> None:
    """책 줄 가운데 글자: 제목, 지은이 · 출판사 · 연도, 상태별 도서관 줄(배지 + 도서관 이름)."""
    b = row["book"]
    # 제목은 HTML로 그린다. 정보나루 제목 끝의 공백이 마크다운 '**…**'를 깨뜨려 별표가 그대로 보였음
    title = html.escape((b.get("bookname") or "제목 없음").strip())
    _link("title", i, f'<strong class="nb-book-title">{title}</strong>', row, act_key)
    meta = [html.escape(str(x).strip()) for x in (b.get("authors"), b.get("publisher"), b.get("publication_year")) if x]
    if meta:
        st.markdown(f'<span class="nb-book-meta">{" · ".join(meta)}</span>', unsafe_allow_html=True)
    st.markdown(_lib_lines(row, homepages), unsafe_allow_html=True)


def _lib_lines(row: dict, homepages: dict[str, str], sep: str = ", ") -> str:
    """상태별 도서관 줄 HTML: 줄마다 상태 배지 + 도서관 이름 (대출 가능한 곳은 홈페이지 링크, 소장 안 한 곳은 빼고).
    책 찾기의 책 줄과 내 책장의 표지 칸이 같이 쓴다."""
    avail = [x for x in row["libs"] if x["loan_available"]]  # 소장 안 한 도서관은 적지 않음
    on_loan = [x for x in row["libs"] if x["has_book"] and not x["loan_available"]]
    unknown = [x for x in row["libs"] if x["has_book"] is None]
    lines = []
    if avail:  # 대출 가능한 도서관은 홈페이지로 연결
        lines.append((_tag("available"), sep.join(_lib_link(x, homepages) for x in avail)))
    if on_loan:
        lines.append((_tag("on_loan"), sep.join(html.escape(x["lib_name"]) for x in on_loan)))
    if unknown:
        lines.append((_tag("unknown"), sep.join(html.escape(x["lib_name"]) for x in unknown)))
    if not lines:
        lines.append((_tag(row["status"]), ""))
    return "".join(f'<span class="nb7-libline">{tag}<span class="nb7-libs">{libs}</span></span>' for tag, libs in lines)


def _open(title: str) -> tuple[dict, list[dict]] | None:
    """페이지 머리: 제목, 프로필·주 이용 도서관 읽기, 테마. 못 쓰면 안내하고 None."""
    s = st.session_state
    st.title(title)
    user_id = (s.get("s_base") or {}).get("user_id") or DEFAULT_USER
    try:
        profile = profile_store.load_profile(user_id)
    except Exception as e:
        st.error(f"프로필을 불러오지 못했습니다: {e}")
        return None
    if profile is None:
        st.error(f"'{user_id}' 프로필이 없습니다.")
        return None
    theme.use_profile(profile)
    libraries = profile.get("libraries") or []
    if not libraries:
        st.info("등록된 주 이용 도서관이 없습니다. '나의 도서관' 탭에서 먼저 등록하세요.")
        return None
    s["b_libraries"], s["b_profile"] = libraries, profile
    return profile, libraries


def _homepages(libraries: list[dict]) -> dict[str, str]:
    try:
        return library_store.library_homepages([x["lib_code"] for x in libraries])
    except Exception:  # 홈페이지를 못 읽으면 링크 없이 이름만
        return {}


def _summary(rows: list[dict], keys: tuple[str, ...]) -> None:
    """권수 요약. '확인 못 함'·'소장 안 함'은 있을 때만."""
    counts = summarize(rows)
    shown = [k for k in keys if counts[k] or k in ("available", "on_loan")]
    for col, key in zip(st.columns(len(shown)), shown):
        with col.container(key=f"b_metric_{key}"):  # 권수 색도 상태 색으로 (base.css)
            st.metric(STATUS[key][0], f"{counts[key]}권")


def render_favorites() -> None:
    """즐겨찾기 페이지: 즐겨찾기한 책마다 주 이용 도서관별 대출 가능 상태. 여기서도 즐겨찾기를 풀 수 있다.
    풀어도 이 화면에 있는 동안은 책 카드를 그대로 두고 버튼만 '선택 안 됨'으로 (다시 누르면 되돌림).
    메뉴로 다시 들어오면 그때의 즐겨찾기만 보인다."""
    s = st.session_state
    _goto_book()
    if _came_back("favorites"):  # 도서 정보에서 뒤로 → 나갈 때 보이던 목록 그대로
        s["f_act"] = True
    opened = _open("내 책장")
    if not opened:
        return
    profile, libraries = opened
    current = profile.get("wishlist") or []
    if not s.pop("f_act", False) or "f_shown" not in s:  # 메뉴로 들어옴 → 지금 즐겨찾기로 새로
        s["f_shown"] = list(current)
    else:  # 이 화면에서 누름 → 푼 책도 남기고, 새로 넣은 책은 덧붙임
        shown = {f["isbn13"] for f in s["f_shown"]}
        s["f_shown"] = s["f_shown"] + [f for f in current if f["isbn13"] not in shown]
    if (s.get("b_error") or "").startswith("즐겨찾기"):  # 이 화면에서 난 오류(담기·빼기 실패)만. 책 찾기의 검색 오류는 그 화면에
        st.error(s.pop("b_error"))
    favorites = s["f_shown"]
    if not favorites:
        st.info("내 책장에 담은 책이 없습니다. '책 찾기'의 책 카드에서 오른쪽 책갈피를 누르세요.")
        return
    libs = sorted(libraries, key=lambda x: x.get("priority") or 99)
    try:
        regions = library_store.library_regions()
    except Exception:
        regions = {}
    with st.spinner("주 이용 도서관에서 찾고 있습니다..."):
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            states = list(pool.map(lambda f: book_states(f["isbn13"], libs, regions), favorites))
    # 표지 주소는 화면에만 (cover_for): 즐겨찾기 담기·빼기(_toggle_fav)는 정해진 서지 항목만 저장한다
    rows = [{"book": {**f, "bookname": f.get("title") or f["isbn13"], "bookImageURL": cover_for(f["isbn13"])},
             "status": book_status(st_), "libs": st_}
            for f, st_ in zip(favorites, states)]
    rows.sort(key=lambda r: STATUS[r["status"]][1])  # 상태 순, 같은 상태는 즐겨찾기한 순서
    marked = favorite_isbns(profile)
    st.markdown(f'<p class="nb7-count">저장한 책 <em>{len(marked)}권</em></p>', unsafe_allow_html=True)
    _summary([r for r in rows if r["book"]["isbn13"] in marked],  # 권수 요약은 아직 즐겨찾기인 책만
             ("available", "on_loan", "unknown", "not_held"))
    homepages = _homepages(libraries)
    # 내 책장은 표지 3열 격자 (v7 디자인): 표지 → 제목 → 상태별 도서관(배지 + 이름, 대출 가능한 곳은 홈페이지 링크),
    # 표지 오른쪽 위에 책갈피(빼기·다시 담기)
    for start in range(0, len(rows), 3):
        for col, (i, row) in zip(st.columns(3), list(enumerate(rows))[start:start + 3]):
            with col:
                _shelf_tile(i, row, marked, homepages)


def _shelf_tile(i: int, row: dict, favorites: set[str], homepages: dict[str, str]) -> None:
    """내 책장 격자의 책 한 권. 표지·제목을 누르면 도서 정보, 책갈피는 즐겨찾기 담기·빼기 (키는 책 카드와 같음)."""
    b = row["book"]
    on = b["isbn13"] in favorites
    title = html.escape(short_title(b.get("bookname") or "") or "제목 없음")
    with st.container(key=f"b_tile_{row['status']}_{i}"):
        _link("cover", i, _cover(b), row, "f_act")
        st.button("즐겨찾기 해제" if on else "즐겨찾기", key=f"b_fav_{'on' if on else 'off'}_{b['isbn13']}",
                  on_click=_toggle_fav, args=(b, not on, "f_act"), help="내 책장에서 빼기" if on else "내 책장에 담기")
        _link("title", i, f'<strong class="nb-book-title">{title}</strong>', row, "f_act")
        st.markdown(f'<div class="nb7-tile-libs">{_lib_lines(row, homepages, sep="<br>")}</div>', unsafe_allow_html=True)


def render() -> None:
    s = st.session_state
    _goto_book()
    if _came_back("search"):  # 도서 정보에서 뒤로 → 다시 검색하지 않고 결과 그대로 (검색 칸 글자는 페이지를 떠나면 지워져 되살림)
        s["b_act"] = True
        s["b_q"] = s["b_query"] if isinstance(s.get("b_query"), str) else ""
    opened = _open("책 찾기")
    if not opened:
        return
    profile, libraries = opened
    if not s.pop("b_act", False):  # 메뉴로 들어오거나 다시 누름 → 초기 화면
        _reset()

    # 검색창은 머리 띠에 걸치는 알약 모양, 그 아래 두 갈래 탭: 제목 검색(검색창 글자) / 관심 키워드(선호 설정)
    with st.container(key="b_searchbox"):
        st.text_input("책 제목", key="b_q", placeholder="책 제목을 입력해 주세요", on_change=_search,
                      label_visibility="collapsed")
    by_keyword = isinstance(s.get("b_query"), list)
    with st.container(key="b_modes", horizontal=True):
        with st.container(key=f"b_mode_title{'' if by_keyword else '_on'}"):
            st.button("제목 검색", key="b_search", on_click=_search, width="stretch")
        with st.container(key=f"b_mode_kw{'_on' if by_keyword else ''}"):
            st.button("관심 키워드", key="b_pref", on_click=_search_prefs, width="stretch",
                      help="선호 설정의 관심 키워드로 찾습니다. 제외 조건에 걸린 책과 읽은 책은 뺍니다.")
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
    st.markdown(f'<p class="nb7-count">검색 결과 <em>{len(visible)}권</em></p>', unsafe_allow_html=True)
    _summary(visible, ("available", "on_loan", "unknown"))
    if isinstance(s["b_query"], list):
        st.caption(f"관심 키워드({', '.join(s['b_query'])})로 찾은 책 {s['b_total']}권 중 "
                   f"전국 대출이 많은 {len(rows)}권을 주 이용 도서관에서 확인했습니다.")
    else:
        st.caption(f"제목이 맞는 책 {s['b_total']}권 중 전국 대출이 많은 {len(rows)}권을 주 이용 도서관에서 확인했습니다. "
                   "제목이 잘 맞는 책부터 보여 줍니다.")
    if not visible:
        st.info(f"확인한 {len(rows)}권은 주 이용 도서관에 없습니다.")
    homepages = _homepages(libraries)
    marked = favorite_isbns(profile)
    for i, row in enumerate(sort_rows(visible, s["b_query"])):
        _book_item(i, row, homepages, marked)
    if s.get("b_has_more"):
        st.button("더 보기", key="b_more", on_click=_more)
