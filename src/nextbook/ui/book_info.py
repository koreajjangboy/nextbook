"""도서 정보 페이지 (U-11): 책 한 권의 정보. 메뉴에는 없고(st.Page visibility="hidden") 주소 /book?isbn=<ISBN13>로 연다.

들어오는 길: 도서 검색·즐겨찾기의 책 카드에서 표지나 제목을 누름(book_search._open_book).
그때 온 화면(session_state bk_from: "search"/"favorites")과 책 정보(bk_book, 검색 결과면 표지 주소 포함)를 남긴다.
주소로 바로 들어오거나 새로고침하면(새 세션) bk_book이 없으므로 ISBN만으로 보이고, '뒤로'는 도서 검색으로.

화면: 위쪽에 '뒤로' 버튼과 '도서 정보' 제목, 그 아래 화면 가운데에 본문(st-key-bk_body, base.css).
페이지 전체는 st-key-bi_page 안에 있고, 테마 꾸밈(Step 4: 표지 뒤 무대·그림자, 내 책장 표시, 도서관 칸, 뒤로 화살표,
머리·바닥 장식)은 base.css의 .st-key-bi_page 규칙과 테마 변수 --nb-bi-*로만 정한다.
본문 윗부분(st-key-bk_top, Step 2): 큰 책 표지(book_search._cover를 그대로, 크기만 base.css에서 키움),
책 제목, 지은이 · 출판사 · 발행 연도, ISBN, 그 아래 '내 책장에 담긴 책' 표시(프로필 wishlist에 있을 때)
또는 같은 자리에 '내 책장에 담기' 버튼(누르면 book_search._toggle_fav로 담고 표시로 바뀜).
본문 아랫부분(st-key-bk_libs, Step 3): '주 이용 도서관' 소제목, 도서관마다 한 칸(이름 → 홈페이지 새 탭, 기준점에서의 거리,
상태 도장 대출 가능·대출 중·확인 못 함).
도서 검색 화면처럼 이 책을 소장하지 않은 도서관은 빼고, 모두 소장하지 않으면 안내 문구만.
거리는 프로필 home_point와 DB의 도서관 좌표(library_store.library_points)로 nearby.distance_km, 소수 한 자리 km.
기준점이나 그 도서관 좌표가 없으면 거리만 숨긴다.

도서관별 상태 (정보나루 호출이 같은 책을 도서 검색할 때보다 늘지 않게):
- 책 카드에서 들어오면 그 카드가 이미 확인한 상태(book_search._open_book이 남긴 bk_states) → 0번
- 주소로 바로 들어오면 book_search.book_states 1번 (지역별 소장 도서관 목록 + 소장한 곳만 bookExist,
  도서 검색에서 책 한 권을 확인하는 것과 같은 수. library_api 하루 캐시도 그대로 쓰임)
결과는 세션 bk_states(날짜·ISBN·주 이용 도서관 코드가 키)에 남겨 다시 그려도(담기 버튼 등) 다시 묻지 않는다.

책 정보를 얻는 곳 (정보나루 호출 최소):
1. 책 카드에서 넘겨받은 책(bk_book) → 정보나루 0번 (빠진 값이 있어도 부르지 않음)
2. 주소로 바로 들어옴 → 프로필 즐겨찾기·읽은 책 목록의 값, 그래도 제목·서지 중 빠진 것이 있으면
   도서 상세(library_api.book_detail, srchDtlList, 30일 캐시) 1번. 결과(실패 포함)는 세션에 남겨 다시 그려도 다시 묻지 않음.
책 표지 주소(bookImageURL, 알라딘)는 이용 조건상 화면에만 쓴다: 넘겨받은 bk_book에서 그리기만 하고
저장(즐겨찾기 담기 포함)·다른 모듈로 넘기지 않는다. 넘겨받은 표지가 없으면(주소로 바로 옴·내 책장에서 옴) book_search.cover_for로 화면용으로만 받는다(없으면 테마 빈 표지).
"""

import html

import streamlit as st

from nextbook import library_api, library_store, nearby, profile_store
from nextbook.ui import book_search, theme

DEFAULT_USER = "demo"
SEARCH_PAGE = "book_search_page.py"
FAVORITES_PAGE = "favorites_page.py"
ORIGIN_PAGES = {"search": SEARCH_PAGE, "favorites": FAVORITES_PAGE, "inbox": "inbox_page.py"}  # inbox: 알림 카드 (12/22)
INFO_FIELDS = ("bookname", "authors", "publisher", "publication_year")  # 화면에 쓰는 서지 (빠지면 상세로 채움)
NONE_HELD = "주 이용 도서관 중 이 책을 가진 곳이 없어요."


def valid_isbn(value: str | None) -> str | None:
    """주소의 isbn 값이 ISBN13(숫자 13자리, 하이픈·공백은 무시)이면 숫자만 돌려주고 아니면 None.
    숫자는 ASCII 0~9만 (str.isdigit은 전각 숫자·위 첨자도 참이라 isascii를 함께 본다)."""
    digits = "".join(str(value or "").replace("-", "").split())
    return digits if len(digits) == 13 and digits.isascii() and digits.isdigit() else None


def _profile() -> dict | None:
    """테마·제목 찾기·즐겨찾기에 쓰는 프로필 (book_search._open과 같이 읽고 theme.use_profile).
    즐겨찾기 담기(book_search._toggle_fav)가 b_profile을 쓰므로 함께 남긴다. 못 읽으면 None (테마는 앱 처음에 정한 그대로)."""
    user_id = theme.session_user()
    try:
        profile = profile_store.load_profile(user_id)
    except Exception:
        return None
    if profile:
        theme.use_profile(profile)
        st.session_state["b_profile"] = profile
    return profile


def _back() -> None:
    """뒤로: 온 화면으로. 그 화면이 결과를 다시 만들지 않고 그대로 보이도록 bk_back을 남긴다."""
    s = st.session_state
    origin = s.pop("bk_from", None)
    if origin not in ORIGIN_PAGES:  # 주소로 바로 들어옴 → 도서 검색 (초기 화면)
        st.switch_page(SEARCH_PAGE)
    s["bk_back"] = origin
    st.switch_page(ORIGIN_PAGES[origin])


def book_for(isbn: str, profile: dict | None) -> dict:
    """보일 책 정보. 책 카드에서 넘겨받은 것(bk_book)이 이 ISBN이면 그것(정보나루 0번),
    아니면 프로필 목록의 값에 빠진 제목·서지를 도서 상세로 채운 것(정보나루 1번 이하)."""
    given = st.session_state.get("bk_book") or {}
    if given.get("isbn13") == isbn:
        return given
    book = {"isbn13": isbn}
    for name in ("wishlist", "read_books"):
        for b in (profile or {}).get(name) or []:
            if b.get("isbn13") == isbn and b.get("title"):
                book = {"isbn13": isbn, "bookname": b["title"], "authors": b.get("authors"),
                        "publisher": b.get("publisher"), "publication_year": b.get("publication_year")}
                break
        if book.get("bookname"):
            break
    if all(book.get(k) for k in INFO_FIELDS):
        return book
    detail = _detail(isbn)
    return {**book, **{k: detail[k] for k in INFO_FIELDS if not book.get(k) and detail.get(k)}}


def _detail(isbn: str) -> dict:
    """도서 상세(srchDtlList, 30일 캐시)의 제목·서지. 세션에 ISBN마다 한 번만 묻는다(실패해도 다시 묻지 않음 → 빈 값)."""
    done = st.session_state.setdefault("bk_detail", {})
    if isbn not in done:
        try:
            d = library_api.book_detail(isbn)
        except Exception:
            d = {}
        done[isbn] = {k: str(d[k]).strip() for k in INFO_FIELDS if str(d.get(k) or "").strip()}
    return done[isbn]


def _head() -> None:
    """위쪽 줄: 뒤로 버튼 + 제목 (휴대폰에서도 한 줄, 가로 컨테이너)."""
    with st.container(horizontal=True, vertical_alignment="center", key="bk_head"):
        if st.button("뒤로", key="bk_back_btn", help="온 화면으로 돌아가기"):  # 앞 화살표는 테마 그림(--nb-bi-back)
            _back()
        st.title("도서 정보")


def _add_fav(book: dict) -> None:
    """'내 책장에 담기' 콜백: 도서 검색의 즐겨찾기 담기(_toggle_fav)를 그대로 쓴다. 표지 주소는 넘기지 않는다.
    _toggle_fav는 실패를 b_error(도서 검색 화면의 오류 칸)에 남기므로, 이 페이지 오류(bk_error)로 옮기고 원래 값은 되살린다."""
    s = st.session_state
    before = s.pop("b_error", None)
    book_search._toggle_fav({k: book[k] for k in ("isbn13", *INFO_FIELDS) if book.get(k)}, True, "bk_act")
    s.pop("bk_act", None)
    error = s.pop("b_error", None)
    if before is not None:
        s["b_error"] = before
    if error:
        s["bk_error"] = error


def _top(book: dict, profile: dict | None) -> None:
    """본문 윗부분: 표지 → 제목 → 지은이 · 출판사 · 연도 → ISBN → 내 책장 표시(또는 담기 버튼)."""
    isbn = book["isbn13"]
    title = html.escape((book.get("bookname") or "").strip() or "제목 정보 없음")
    meta = [html.escape(str(x).strip()) for x in (book.get("authors"), book.get("publisher"),
                                                    book.get("publication_year")) if str(x or "").strip()]
    cover_book = {**book, "bookname": (book.get("bookname") or "").strip() or "제목 정보 없음"}
    if not cover_book.get("bookImageURL"):  # 주소로 바로 왔거나 내 책장에서 왔으면 표지를 화면용으로만 받음
        cover_book["bookImageURL"] = book_search.cover_for(book.get("isbn13"))
    with st.container(key="bk_top"):
        st.markdown(
            f'<div class="nb-bookinfo-cover">{book_search._cover(cover_book)}</div>'
            f'<h2 class="nb-bookinfo-title">{title}</h2>'
            + (f'<p class="nb-bookinfo-meta">{" · ".join(meta)}</p>' if meta else "")
            + f'<p class="nb-bookinfo-isbn">ISBN {isbn}</p>', unsafe_allow_html=True)
        if not profile:  # 프로필을 못 읽으면 즐겨찾기 여부를 알 수 없어 표시도 버튼도 없음
            return
        if isbn in book_search.favorite_isbns(profile):
            st.markdown('<p class="nb-bookinfo-fav"><span class="nb-bookinfo-fav-icon" aria-hidden="true"></span>'
                        '내 책장에 담긴 책</p>', unsafe_allow_html=True)
        else:
            st.button("내 책장에 담기", key="bk_fav_add", on_click=_add_fav, args=(book,),
                      help="즐겨찾기(내 책장)에 담습니다.")
        if st.session_state.get("bk_error"):
            st.error(st.session_state.pop("bk_error"))


def library_states(isbn: str, libraries: list[dict]) -> list[dict]:
    """주 이용 도서관(우선순위 순)마다 이 책의 상태 (book_search.book_states 결과 모양).
    책 카드가 남긴 것이나 앞서 물은 것이 세션에 있으면 그대로(0번), 없으면 스피너와 함께 한 번 묻고 남긴다."""
    libs = sorted(libraries, key=lambda x: x.get("priority") or 99)
    key = book_search.states_key(isbn, libs)
    done = st.session_state.setdefault("bk_states", {})
    if key not in done:
        try:
            regions = library_store.library_regions()
        except Exception:  # DB를 못 읽으면 도서관마다 직접 묻는다 (도서 검색과 같음)
            regions = {}
        with st.spinner("주 이용 도서관에서 찾고 있습니다..."):
            done[key] = book_search.book_states(isbn, libs, regions)
    return done[key]


def distances(profile: dict, codes: list[str]) -> dict[str, float]:
    """도서관 코드 → 기준점(home_point)에서의 거리(km). 기준점이 없거나 좌표를 못 읽으면 빈 값(거리만 숨김)."""
    point = profile.get("home_point") or {}
    lat, lon = point.get("lat"), point.get("lon")
    if lat is None or lon is None:
        return {}
    try:
        points = library_store.library_points(codes)
    except Exception:
        return {}
    return {code: nearby.distance_km(lat, lon, p[0], p[1]) for code, p in points.items()}


def _state_of(lib: dict) -> str:
    if lib["has_book"] is None:
        return "unknown"
    return "available" if lib["loan_available"] else ("on_loan" if lib["has_book"] else "not_held")


def _lib_row(lib: dict, status: str, homepages: dict[str, str], km: float | None) -> str:
    """도서관 한 칸 HTML: 왼쪽에 이름(홈페이지 링크)·거리, 오른쪽에 상태 도장."""
    dist = f'<span class="nb-bookinfo-lib-dist">{km:.1f}km</span>' if km is not None else ""
    return (f'<div class="nb-bookinfo-lib nb-bookinfo-lib-{status}">'
            f'<div class="nb-bookinfo-lib-text"><span class="nb-bookinfo-lib-name">'
            f'{book_search._lib_link(lib, homepages)}</span>{dist}</div>{book_search._tag(status)}</div>')


def _libraries(isbn: str, profile: dict | None) -> None:
    """본문 아랫부분: 주 이용 도서관별 이 책의 상태."""
    with st.container(key="bk_libs"):
        st.markdown('<h3 class="nb-bookinfo-libs-title">주 이용 도서관</h3>', unsafe_allow_html=True)
        if not profile:
            st.info("프로필을 불러오지 못해 주 이용 도서관의 대출 상태를 볼 수 없습니다.")
            return
        libraries = profile.get("libraries") or []
        if not libraries:
            st.info("등록된 주 이용 도서관이 없습니다. '주 이용 도서관' 메뉴에서 먼저 등록하세요.")
            return
        states = library_states(isbn, libraries)
        shown = [(x, _state_of(x)) for x in states if _state_of(x) != "not_held"]  # 소장 안 함은 뺌 (도서 검색과 같음)
        if shown:
            codes = [x["lib_code"] for x, _ in shown]
            homepages = book_search._homepages([{"lib_code": c} for c in codes])
            km = distances(profile, codes)
            st.markdown('<div class="nb-bookinfo-libs">'
                        + "".join(_lib_row(x, status, homepages, km.get(x["lib_code"])) for x, status in shown)
                        + "</div>", unsafe_allow_html=True)
        else:
            st.markdown(f'<p class="nb-bookinfo-libs-none">{NONE_HELD}</p>', unsafe_allow_html=True)


def render() -> None:
    profile = _profile()
    # 페이지 전체를 bi_page로 감싼다: 테마 꾸밈(Step 4: 표지 무대·그림자, 내 책장 표시, 도서관 칸, 뒤로 버튼,
    # 머리·바닥 장식)은 base.css의 .st-key-bi_page 규칙과 테마 변수(--nb-bi-*)로만 정한다
    with st.container(key="bi_page"):
        _head()
        isbn = valid_isbn(st.query_params.get("isbn"))
        with st.container(key="bk_body"):
            if not isbn:
                st.info("어떤 책인지 알 수 없습니다. 주소에 ISBN13(숫자 13자리)이 없거나 잘못되었습니다. "
                        "도서 검색에서 책을 찾아 표지나 제목을 눌러 주세요.")
                if st.button("도서 검색으로", key="bk_to_search"):
                    st.session_state.pop("bk_from", None)
                    st.switch_page(SEARCH_PAGE)
                return
            _top(book_for(isbn, profile), profile)
            _libraries(isbn, profile)
