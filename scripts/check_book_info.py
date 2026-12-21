"""도서 정보 페이지(U-11, ui/book_info.py)를 검사한다 (Step 5 정리 검사).

검사하는 것
1. ISBN 판정(valid_isbn): 하이픈·공백은 무시, 숫자 13자리만. 없음·짧음·ISBN10·문자 섞임·14자리는 안내 + '도서 검색으로'
2. 도서관별 상태 판정: 대출 가능·대출 중·확인 못 함(bookExist 실패)·소장 안 함(목록에서 빠짐), 지역 모름·소장 목록 실패는
   도서관마다 직접 조회, 모두 소장 안 함이면 안내 문구. 우선순위 순서
3. 거리: 기준점(home_point)에서 도서관 좌표까지 소수 한 자리 km(위도 0.01도 ≈ 1.1km로 따로 확인),
   좌표 없는 도서관·기준점 없음·좌표 읽기 실패는 거리만 숨김(기준점 없으면 좌표도 안 읽음)
4. 표지·서지 없는 경우: 표지 주소 없음 → 테마 빈 표지에 제목, 서지가 비면 서지 줄 없이 '제목 정보 없음',
   일부만 있으면 있는 것만. 제목의 HTML 글자는 이스케이프
5. 즐겨찾기 담기·표시 전환: 담기 버튼 → 프로필 wishlist에 저장(표지 주소 없이) → 같은 자리가 '내 책장에 담긴 책'으로,
   이미 담긴 책은 처음부터 표시, 저장 실패면 이 페이지에 오류·버튼 그대로, 프로필을 못 읽으면 둘 다 없음
6. 정보나루 호출 수: 책 카드에서 들어오면 0번 더, 주소로 바로 열면 도서 검색에서 그 책 한 권을 확인하는 것과 같은 수,
   다시 그려도(담기 등) 그대로

정보나루는 가짜 함수(호출을 셈), 프로필·도서관 지역·좌표·홈페이지도 가짜. requests는 막아 외부 호출 0번.
앱 첫 화면(알림함)이 DB를 읽으므로 임시 DB 스키마를 쓰고 끝나면 지운다 (public demo 데이터는 건드리지 않음).
실행: uv run python scripts/check_book_info.py   (성공하면 '모두 통과', 종료 코드 0)
"""

import copy
import os
import sys
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(errors="replace")

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

import re  # noqa: E402
import requests  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from nextbook import db, library_api, library_store, nearby, profile_store  # noqa: E402
from nextbook.ui import book_info  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")

# 주 이용 도서관 (일부러 우선순위와 다른 순서로 둠). L5는 지역을 모름 → 직접 묻기
LIBS = [{"lib_code": "L3", "lib_name": "다 도서관", "priority": 3},
        {"lib_code": "L1", "lib_name": "가 도서관", "priority": 1},
        {"lib_code": "L2", "lib_name": "나 도서관", "priority": 2},
        {"lib_code": "L4", "lib_name": "라 도서관", "priority": 4},
        {"lib_code": "L5", "lib_name": "마 도서관", "priority": 5}]
REGIONS = {"L1": 11, "L2": 11, "L3": 31, "L4": 31}
HOMEPAGES = {"L2": "https://na.example.kr"}
POINT = {"lat": 37.5665, "lon": 126.9780}
POINTS = {"L1": (37.5765, 126.9780),   # 북쪽으로 위도 0.01도 ≈ 1.11km
          "L2": (37.5665, 127.0080)}   # 동쪽으로 경도 0.03도 ≈ 2.65km. L3·L5는 좌표 없음

MIX = "9791100000001"      # L1 대출 가능, L2 대출 중, L3 확인 못 함, L4 소장 안 함, L5(지역 모름) 대출 가능
RFAIL = "9791100000002"    # 지역 11 소장 목록 실패 → L1·L2 직접: L1 대출 중, L2 소장 안 함. L5 소장 안 함
NONE = "9791100000003"     # 어디에도 없음
BARE = "9791100000004"     # 서지·표지 없음 (상세도 빈 값)
PART = "9791100000005"     # 상세에 제목·연도만
EVIL = "9791100000006"     # 제목에 HTML 글자
SRCH = "9791100000007"     # 도서 검색 결과(표지 주소 있음)에서 들어오는 책

HOLDERS = {(MIX, 11): ["L1", "L2"], (MIX, 31): ["L3"],
           (RFAIL, 11): "fail", (RFAIL, 31): [],
           (SRCH, 11): ["L1"]}
EXISTS = {("L1", MIX): (True, True), ("L2", MIX): (True, False), ("L3", MIX): "fail", ("L5", MIX): (True, True),
          ("L1", RFAIL): (True, False),
          ("L1", SRCH): (True, True)}
DETAIL = {MIX: {"bookname": "섞인 상태 책 ", "authors": "가 지음", "publisher": "시험출판", "publication_year": "2023"},
          RFAIL: {"bookname": "지역 실패 책", "authors": "나"},
          NONE: {"bookname": "아무 데도 없는 책"},
          PART: {"bookname": "일부만 있는 책", "publication_year": "2021"},
          EVIL: {"bookname": "<b>굵게</b> & 책", "authors": "<i>누구</i>"}}
SEARCH_BOOKS = [{"bookname": "검색 시험 도서", "authors": "검", "publisher": "검출판", "publication_year": "2022",
                 "isbn13": SRCH, "bookImageURL": "http://image.example.kr/srch.jpg"}]

BASE_PROFILE = {"user_id": "demo", "libraries": LIBS, "ui_theme": "passport",
                "home_point": POINT, "interests": {"keywords": []}, "wishlist": [], "read_books": []}
STATE: dict = {}
calls = {"holding": [], "exists": [], "detail": [], "search": []}
http_calls: list[str] = []

OK = '<span class="nb-status nb-status-available">대출 가능</span>'
BUSY = '<span class="nb-status nb-status-on_loan">대출 중</span>'
UNKNOWN = '<span class="nb-status nb-status-unknown">확인 못 함</span>'


# ---- 가짜 정보나루·프로필 ----
def no_http(url, *args, **kwargs):
    http_calls.append(str(url))
    raise AssertionError(f"외부 호출 금지: {url}")


def fake_holding(isbn13, region, **kwargs):
    calls["holding"].append((isbn13, region))
    found = HOLDERS.get((isbn13, region), [])
    if found == "fail":
        raise library_api.LibraryAPIError("가짜 실패")
    return [{"libCode": c} for c in found]


def fake_exists(lib_code, isbn13):
    calls["exists"].append((lib_code, isbn13))
    state = EXISTS.get((lib_code, isbn13), (False, False))
    if state == "fail":
        raise library_api.LibraryAPIError("가짜 실패")
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": state[0], "loan_available": state[1]}


def fake_detail(isbn13):
    calls["detail"].append(isbn13)
    return dict(DETAIL.get(isbn13, {}))


def fake_search(title=None, keyword=None, page=1, page_size=10, **kwargs):
    calls["search"].append(title or keyword)
    q = title or keyword
    found = [b for b in SEARCH_BOOKS if q in b["bookname"]]
    return found[(page - 1) * page_size:page * page_size], len(found)


def fake_load(user_id, *a, **k):
    if STATE.get("load_fail"):
        raise RuntimeError("DB 없음")
    return copy.deepcopy(STATE["profile"])


def fake_add(user_id, list_name, book):
    assert user_id == "demo" and list_name == "wishlist", (user_id, list_name)
    if STATE.get("add_fail"):
        raise RuntimeError("DB 없음")
    p = STATE["profile"]
    p["wishlist"] = [b for b in p["wishlist"] if b["isbn13"] != book["isbn13"]] + [book]
    return copy.deepcopy(p)


def fake_remove(user_id, list_name, isbn13):
    p = STATE["profile"]
    p["wishlist"] = [b for b in p["wishlist"] if b["isbn13"] != isbn13]
    return copy.deepcopy(p)


def reset(**profile) -> None:
    STATE.clear()
    STATE["profile"] = {**copy.deepcopy(BASE_PROFILE), **profile}


def lib_calls() -> int:
    return len(calls["holding"]) + len(calls["exists"])


def total_calls() -> int:
    return sum(len(v) for v in calls.values())


def text_of(at) -> str:
    return "\n".join(m.value for m in at.markdown)


def open_direct(isbn: str | None):
    """새 세션으로 /book?isbn=<isbn> (주소로 바로 열기·새로고침)."""
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_page.py")
    if isbn is not None:
        at.query_params["isbn"] = isbn
    at = at.run()
    assert not at.exception, at.exception
    assert at.title[0].value == "도서 정보", [t.value for t in at.title]
    return at


def buttons(at) -> list[str]:
    return [b.key for b in at.button if b.key and b.key.startswith("bk_")]


# ---- 1. ISBN ----
def check_isbn() -> None:
    v = book_info.valid_isbn
    assert v("9788966262472") == "9788966262472"
    assert v("978-89-6626-247-2") == "9788966262472" and v(" 978 8966 262472 ") == "9788966262472"
    for bad in (None, "", "12345", "8966262473", "97889662624x2", "97889662624720", "９７８８９６６２６２４７２"):
        assert v(bad) is None, bad
    # 페이지: 잘못된 값이면 본문 대신 안내 + 도서 검색 버튼, 정보나루 0번
    reset()
    before = total_calls()
    for bad in (None, "", "12345", "8966262473", "97889662624x2", "97889662624720"):
        at = open_direct(bad)
        assert any("ISBN13" in x.value for x in at.info), (bad, [x.value for x in at.info])
        assert "nb-bookinfo-title" not in text_of(at) and buttons(at) == ["bk_back_btn", "bk_to_search"], buttons(at)
    at = at.button(key="bk_to_search").click().run()
    assert at.title[0].value == "책 찾기"
    # 하이픈 섞인 ISBN13은 숫자만으로 열림
    at = open_direct("979-11-0000000-1")
    assert f"ISBN {MIX}" in text_of(at) and not at.info, [x.value for x in at.info]
    assert total_calls() - before == 1 + 6, "잘못된 ISBN은 0번, 하이픈 섞인 MIX만 상세 1번 + 도서관 6번"
    print("ISBN 판정 OK (하이픈·공백 무시, 없음·짧음·ISBN10·문자·14자리·전각 숫자 → 안내 + 도서 검색 버튼, 정보나루 0번)")


# ---- 2·3. 상태 판정과 거리 ----
def lib_rows(text: str) -> list[tuple[str, str, str | None]]:
    """(이름, 상태, 거리) 목록 (화면 순서)."""
    import re
    rows = []
    for m in re.finditer(r'<div class="nb-bookinfo-lib nb-bookinfo-lib-(\w+)">(.*?)</div><span class="nb-status', text):
        name = re.sub(r"<[^>]+>", "", re.search(r'nb-bookinfo-lib-name">(.*?)</span>', m.group(2)).group(1))
        dist = re.search(r'nb-bookinfo-lib-dist">([\d.]+)km<', m.group(2))
        rows.append((name, m.group(1), dist.group(1) if dist else None))
    return rows


def check_states_and_distance() -> None:
    assert book_info._state_of({"has_book": True, "loan_available": True}) == "available"
    assert book_info._state_of({"has_book": True, "loan_available": False}) == "on_loan"
    assert book_info._state_of({"has_book": False, "loan_available": False}) == "not_held"
    assert book_info._state_of({"has_book": None, "loan_available": False}) == "unknown"

    # 거리 함수: 기준점 없음 → 좌표도 안 읽음, 좌표 읽기 실패 → 빈 값
    with mock.patch.object(library_store, "library_points", return_value=POINTS) as pts:
        assert book_info.distances({"home_point": None}, ["L1"]) == {} and not pts.called
        assert book_info.distances({"home_point": {"lat": 37.5}}, ["L1"]) == {} and not pts.called
        km = book_info.distances({"home_point": POINT}, ["L1", "L2", "L3"])
        assert set(km) == {"L1", "L2"} and abs(km["L1"] - 1.112) < 0.01 and abs(km["L2"] - 2.65) < 0.02, km
    with mock.patch.object(library_store, "library_points", side_effect=RuntimeError("DB 없음")):
        assert book_info.distances({"home_point": POINT}, ["L1"]) == {}

    # 화면: 섞인 상태 (우선순위 순, 소장 안 함 L4 빠짐, 지역 모르는 L5는 직접 조회)
    reset()
    before = dict((k, len(v)) for k, v in calls.items())
    with mock.patch.object(library_store, "library_points", return_value=POINTS):
        at = open_direct(MIX)
    text = text_of(at)
    rows = lib_rows(text)
    assert rows == [("가 도서관", "available", "1.1"), ("나 도서관", "on_loan", "2.6"),
                    ("다 도서관", "unknown", None), ("마 도서관", "available", None)], rows
    assert "라 도서관" not in text and "소장 안 함" not in text
    assert text.count(OK) == 2 and text.count(BUSY) == 1 and text.count(UNKNOWN) == 1
    assert '<a class="nb-lib-link" href="https://na.example.kr" target="_blank" rel="noopener">나 도서관</a>' in text
    assert f'<p class="nb-bookinfo-libs-note">{book_info.LIBS_NOTE}</p>' in text
    new_h = calls["holding"][before["holding"]:]
    new_e = calls["exists"][before["exists"]:]
    assert sorted(new_h) == [(MIX, 11), (MIX, 31)], new_h
    assert sorted(new_e) == [("L1", MIX), ("L2", MIX), ("L3", MIX), ("L5", MIX)], "소장한 곳 + 지역 모름만 bookExist"
    print(f"상태 판정 OK (대출 가능·대출 중·확인 못 함, 소장 안 함 빠짐, 우선순위 순, 지역 모름 직접 조회 / 도서관 6번)")
    print("거리 OK (1.1·2.6km, 좌표 없는 도서관·기준점 없음·좌표 실패는 거리만 숨김, 기준점 없으면 좌표 안 읽음)")

    # 소장 목록 조회가 실패한 지역은 도서관마다 직접 조회
    start = lib_calls()
    with mock.patch.object(library_store, "library_points", return_value=POINTS):
        at = open_direct(RFAIL)
    rows = lib_rows(text_of(at))
    assert rows == [("가 도서관", "on_loan", "1.1")], rows
    assert lib_calls() - start == 2 + 3, ("소장 목록 2지역 + L1·L2(지역 실패)·L5(지역 모름) 직접", lib_calls() - start)
    # 어디에도 없음 → 안내 문구, 도장 없음, 전날 기준 안내는 그대로
    at = open_direct(NONE)
    text = text_of(at)
    assert f'<p class="nb-bookinfo-libs-none">{book_info.NONE_HELD}</p>' in text and "nb-status" not in text
    assert book_info.LIBS_NOTE in text
    # 기준점 없음 → 거리 숨김
    reset(home_point=None)
    with mock.patch.object(library_store, "library_points", return_value=POINTS) as pts:
        at = open_direct(MIX)
        assert all(d is None for _, _, d in lib_rows(text_of(at))) and not pts.called
    # 지역을 못 읽으면 모두 직접 조회 (도서 검색과 같음)
    reset()
    start = len(calls["exists"])
    with mock.patch.object(library_store, "library_regions", side_effect=RuntimeError("DB 없음")):
        at = open_direct(MIX)
    assert len(calls["exists"]) - start == 5 and len(lib_rows(text_of(at))) == 4
    # 주 이용 도서관 없음 → 안내, 조회 0번
    reset(libraries=[])
    start = lib_calls()
    at = open_direct(MIX)
    assert any("주 이용 도서관이 없습니다" in x.value for x in at.info) and lib_calls() == start
    print("지역 소장 목록 실패·지역 못 읽음 → 직접 조회, 모두 소장 안 함 안내, 주 이용 도서관 없음 안내 OK")


# ---- 4. 표지·서지 없는 경우 ----
def check_missing_info() -> None:
    reset()
    at = open_direct(BARE)
    text = text_of(at)
    # v7 디자인: 표지 사진 없는 책은 제목에 따라 네 가지 가죽 중 하나(nb-cover-v0~3)
    assert re.search(r'<div class="nb-bookinfo-cover"><div class="nb-book-cover nb-book-cover-none nb-cover-v[0-3]" '
                     r'aria-hidden="true"><span>제목 정보 없음</span></div></div>', text), text
    assert '<h2 class="nb-bookinfo-title">제목 정보 없음</h2>' in text and "nb-bookinfo-meta" not in text
    assert f'<p class="nb-bookinfo-isbn">ISBN {BARE}</p>' in text
    n = calls["detail"].count(BARE)
    at = at.run()
    assert calls["detail"].count(BARE) == n == 1, "빈 상세도 세션에 남겨 다시 묻지 않음"
    at = open_direct(PART)
    text = text_of(at)
    assert ">일부만 있는 책</h2>" in text and '<p class="nb-bookinfo-meta">2021</p>' in text, "있는 서지만"
    assert "<img" not in text, "상세는 표지 주소를 주지 않으므로 빈 표지"
    at = open_direct(EVIL)
    text = text_of(at)
    assert "&lt;b&gt;굵게&lt;/b&gt; &amp; 책</h2>" in text and "<b>굵게</b>" not in text, "제목 HTML 이스케이프"
    assert '<p class="nb-bookinfo-meta">&lt;i&gt;누구&lt;/i&gt;</p>' in text
    # 프로필 읽은 책 목록에 서지가 다 있으면 상세 0번
    reset(read_books=[{"isbn13": BARE, "title": "읽은 책 제목", "authors": "저자", "publisher": "출판",
                       "publication_year": "2020"}])
    n = len(calls["detail"])
    at = open_direct(BARE)
    assert ">읽은 책 제목</h2>" in text_of(at) and len(calls["detail"]) == n
    # 상세 조회 자체가 실패해도 화면은 뜸
    reset()
    with mock.patch.object(library_api, "book_detail", side_effect=library_api.LibraryAPIError("가짜 실패")) as f:
        at = open_direct(PART)
        at = at.run()
        assert "제목 정보 없음</h2>" in text_of(at) and f.call_count == 1
    print("표지·서지 없는 경우 OK (빈 표지에 '제목 정보 없음', 서지 줄 없음, 있는 서지만, HTML 이스케이프, "
          "읽은 책 서지면 상세 0번, 상세 실패도 화면 유지·1번만)")


# ---- 5. 즐겨찾기 담기·표시 전환 ----
def check_favorites() -> None:
    reset()
    at = open_direct(MIX)
    assert "bk_fav_add" in buttons(at) and "내 책장에 담긴 책" not in text_of(at)
    start = total_calls()
    at = at.button(key="bk_fav_add").click().run()
    assert not at.exception, at.exception
    assert [b["isbn13"] for b in STATE["profile"]["wishlist"]] == [MIX]
    saved = STATE["profile"]["wishlist"][0]
    assert saved["title"] == "섞인 상태 책" and saved["publisher"] == "시험출판" and saved.get("added_on"), saved
    assert "bookImageURL" not in saved
    assert "내 책장에 담긴 책" in text_of(at) and "bk_fav_add" not in buttons(at), "같은 자리가 표시로"
    assert total_calls() == start, "담기로 다시 그려도 정보나루 0번"
    # 새로 열어도 담긴 책은 처음부터 표시
    at = open_direct(MIX)
    assert "내 책장에 담긴 책" in text_of(at) and "bk_fav_add" not in buttons(at)
    # 저장 실패 → 이 페이지에 오류, 버튼 그대로, 도서 검색 오류 칸(b_error)은 건드리지 않음
    reset()
    STATE["add_fail"] = True
    at = open_direct(MIX)
    at = at.button(key="bk_fav_add").click().run()
    assert any("즐겨찾기 저장 실패" in e.value for e in at.error) and "b_error" not in at.session_state
    assert "bk_fav_add" in buttons(at) and not STATE["profile"]["wishlist"]
    # 프로필을 못 읽음 → 표시도 버튼도 없음, 도서관 안내
    reset()
    STATE["load_fail"] = True
    at = open_direct(MIX)
    assert "bk_fav_add" not in buttons(at) and "내 책장에 담긴 책" not in text_of(at)
    assert any("프로필을 불러오지 못해" in x.value for x in at.info)
    print("즐겨찾기 OK (담기 → wishlist 저장·표지 주소 없음 → 표시로, 다시 열어도 표시, 저장 실패 안내, 프로필 못 읽음)")


# ---- 6. 도서 검색 → 도서 정보 → 뒤로 (호출 수) ----
def check_from_search() -> int:
    reset()
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_search_page.py").run()
    start = lib_calls()
    at = at.text_input(key="b_q").set_value("검색 시험").run()
    assert not at.exception, at.exception
    search_cost = lib_calls() - start
    before = total_calls()
    with mock.patch.object(library_store, "library_points", return_value=POINTS):
        at = at.button(key="b_open_cover_0").click().run()
    assert not at.exception, at.exception
    assert at.title[0].value == "도서 정보"
    text = text_of(at)
    assert '<img class="nb-book-cover" src="https://image.example.kr/srch.jpg"' in text, "http 표지 주소는 https로"
    assert '<p class="nb-bookinfo-meta">검 · 검출판 · 2022</p>' in text
    assert lib_rows(text) == [("가 도서관", "available", "1.1")], lib_rows(text)
    at = at.button(key="bk_fav_add").click().run()
    assert "bookImageURL" not in STATE["profile"]["wishlist"][0], "검색에서 온 책도 표지 주소는 저장 안 함"
    assert total_calls() == before, ("책 카드에서 들어오면 정보나루 0번 더", total_calls() - before)
    at = at.button(key="bk_back_btn").click().run()
    assert at.title[0].value == "책 찾기" and at.text_input(key="b_q").value == "검색 시험"
    assert total_calls() == before, "뒤로도 다시 검색하지 않음"
    # 같은 책을 주소로 바로 열면 도서 검색에서 그 책 한 권을 확인하는 것과 같은 수
    STATE["profile"]["wishlist"] = []
    start = lib_calls()
    at = open_direct(SRCH)
    direct_cost = lib_calls() - start
    assert direct_cost == search_cost, (direct_cost, search_cost)
    at = at.run()
    assert lib_calls() - start == direct_cost, "다시 그려도 그대로"
    print(f"도서 검색 → 도서 정보 → 뒤로 OK (검색 때 도서관 {search_cost}번, 들어가서·담기·뒤로 0번 더 / "
          f"주소로 바로 열면 도서관 {direct_cost}번 + 상세 1번)")
    return search_cost


def main() -> None:
    db.migrate()
    try:
        with mock.patch.object(library_api, "search_books_page", fake_search), \
             mock.patch.object(library_api, "libraries_holding_book", fake_holding), \
             mock.patch.object(library_api, "book_exists", fake_exists), \
             mock.patch.object(library_api, "book_detail", fake_detail), \
             mock.patch.object(library_store, "library_regions", return_value=REGIONS), \
             mock.patch.object(library_store, "library_homepages", return_value=HOMEPAGES), \
             mock.patch.object(library_store, "library_points", return_value={}), \
             mock.patch.object(profile_store, "load_profile", side_effect=fake_load), \
             mock.patch.object(profile_store, "add_book", fake_add), \
             mock.patch.object(profile_store, "remove_book", fake_remove), \
             mock.patch.object(requests, "get", no_http), \
             mock.patch.object(requests, "post", no_http), \
             mock.patch.object(requests.Session, "request", no_http):
            check_isbn()
            check_states_and_distance()
            check_missing_info()
            check_favorites()
            check_from_search()
        assert not http_calls, http_calls
        print(f"가짜 정보나루 호출 합계: 소장 목록 {len(calls['holding'])}번, bookExist {len(calls['exists'])}번, "
              f"상세 {len(calls['detail'])}번, 검색 {len(calls['search'])}번 / 실제 외부 호출 0번")
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')


if __name__ == "__main__":
    main()
