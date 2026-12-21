"""도서 검색 페이지를 검사한다: 책 이름 검색 → 주 이용 도서관 전체의 대출 가능·대출 중·소장 안 함 정리.

흐름: 제목 검색(srchBooks) → 책마다 지역별 소장 도서관 목록(libSrchByBook)으로 거르기 → 소장한 곳에만 bookExist.
지역을 모르거나 소장 목록 조회가 실패한 지역의 도서관은 도서관마다 직접 bookExist. '더 보기'로 다음 쪽.
정보나루·도서관 지역(DB)은 가짜 함수, 프로필도 가짜. 외부 호출은 0번.
알림함(첫 화면)이 DB를 읽으므로 임시 DB 스키마를 쓰고 끝나면 지운다.
실행: uv run python scripts/check_book_search.py
"""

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

import requests  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from nextbook import db, library_api, library_store, profile_store  # noqa: E402
from nextbook.ui import book_search  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")
LIBS = [{"lib_code": "L1", "lib_name": "가 도서관", "priority": 1},
        {"lib_code": "L2", "lib_name": "나 도서관", "priority": 2},
        {"lib_code": "L3", "lib_name": "다 도서관", "priority": 3},
        {"lib_code": "L4", "lib_name": "라 도서관", "priority": 4}]  # L4는 지역을 모름 → 직접 묻기
REGIONS = {"L1": 11, "L2": 11, "L3": 31, "X9": 11}
HOMEPAGES = {"L3": "https://da.example.kr"}  # L1·L2는 홈페이지 없음 → 링크 없이 이름
PROFILE = {"user_id": "demo", "libraries": LIBS, "ui_theme": "manuscript",
           "interests": {"keywords": ["빌릴", "책"]},       # 선호 도서 검색에 쓰는 관심 키워드
           "exclude": {"keywords": ["실패"]},               # '확인 실패 책'은 제외
           "read_books": [{"isbn13": "003"}],              # '없는 책'은 이미 읽음
           "wishlist": []}                                 # 즐겨찾기 (가짜 add_book·remove_book이 바꿈)


def fake_add_book(user_id, list_name, book):
    assert user_id == "demo" and list_name == "wishlist"
    PROFILE["wishlist"] = [b for b in PROFILE["wishlist"] if b["isbn13"] != book["isbn13"]] + [book]
    return PROFILE


def fake_remove_book(user_id, list_name, isbn13):
    PROFILE["wishlist"] = [b for b in PROFILE["wishlist"] if b["isbn13"] != isbn13]
    return PROFILE
BOOKS = [
    # 끝 공백: 정보나루 제목에 실제로 있음 (굵은 글씨가 깨졌던 원인)
    {"bookname": "빌릴 수 있는 책 ", "authors": "병", "publisher": "출판1", "publication_year": "2020", "isbn13": "001"},
    {"bookname": "대출 중인 책", "authors": "을", "isbn13": "002"},
    {"bookname": "없는 책", "isbn13": "003"},
    {"bookname": "확인 실패 책", "isbn13": "004"},
    {"bookname": "빌릴 수 있는 책(중복)", "isbn13": "001"},
    {"bookname": "ISBN 없는 책", "isbn13": ""},
    {"bookname": "다음 쪽 책", "isbn13": "005"},
    # 도서 정보 페이지(U-11) 확인용: ISBN13 모양, 표지 주소 있음. 이름에 '책'이 없어 위 검색들에는 걸리지 않음
    {"bookname": "정보 페이지 시험", "authors": "정", "isbn13": "9788966262472",
     "bookImageURL": "http://image.example.kr/cover.jpg"},
    # 도서 정보 페이지 주 이용 도서관 목록(Step 3) 확인용: L1 대출 가능, L2 대출 중, L3 확인 못 함, L4 소장 안 함
    {"bookname": "도서관 상태 시험", "authors": "상", "isbn13": "9790000000011"},
]
INFO_ISBN = "9788966262472"
LIBS_ISBN = "9790000000011"
NONE_ISBN = "9790000000028"  # 주 이용 도서관 어디에도 없음
HOLDERS = {  # (ISBN, 지역) → 소장 도서관. "fail"이면 조회 실패
    (INFO_ISBN, 11): ["L1"],
    (LIBS_ISBN, 11): ["L1", "L2"], (LIBS_ISBN, 31): ["L3"],
    ("001", 11): ["L1", "X9"], ("001", 31): ["L3"],
    ("002", 11): ["L2"],
    ("004", 31): "fail",
    ("005", 11): ["L1"],
}
EXISTS = {  # (도서관, ISBN) → (소장, 대출 가능). "fail"이면 조회 실패. 없으면 소장 안 함
    ("L1", "001"): (True, False), ("L3", "001"): (True, True),
    ("L2", "002"): (True, False),
    ("L3", "004"): "fail",
    ("L1", "005"): (True, True),
    ("L1", INFO_ISBN): (True, True),
    ("L1", LIBS_ISBN): (True, True), ("L2", LIBS_ISBN): (True, False), ("L3", LIBS_ISBN): "fail",
}
POINT = {"lat": 37.5665, "lon": 126.9780}  # 기준점 (시험용)
POINTS = {"L1": (37.5765, 126.9780), "L2": (37.5665, 127.0080)}  # L3·L4는 좌표 없음 → 거리 숨김
http_calls: list[str] = []
exist_calls: list[tuple] = []
holder_calls: list[tuple] = []


def no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def fake_search_books_page(title=None, keyword=None, page=1, page_size=10, **kwargs):
    q = title or keyword
    found = [b for b in BOOKS if q in b["bookname"]]
    return found[(page - 1) * page_size:page * page_size], len(found)


def fake_holding(isbn13, region, **kwargs):
    holder_calls.append((isbn13, region))
    found = HOLDERS.get((isbn13, region), [])
    if found == "fail":
        raise library_api.LibraryAPIError("가짜 실패")
    return [{"libCode": c} for c in found]


detail_calls: list[str] = []
DETAIL = {INFO_ISBN: {"bookname": "정보 페이지 시험 ", "authors": "정 지음", "publisher": "시험출판",
                      "publication_year": "2024", "isbn13": INFO_ISBN}}  # 표지 주소는 book_detail이 지우고 줌


def fake_book_detail(isbn13):
    detail_calls.append(isbn13)
    return dict(DETAIL.get(isbn13, {}))


def fake_book_exists(lib_code, isbn13):
    exist_calls.append((lib_code, isbn13))
    state = EXISTS.get((lib_code, isbn13), (False, False))
    if state == "fail":
        raise library_api.LibraryAPIError("가짜 실패")
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": state[0], "loan_available": state[1]}


def check_function() -> None:
    r = book_search.search_page("책", LIBS, page=1)
    assert r["total"] == 7 and [x["book"]["isbn13"] for x in r["rows"]] == ["001", "002", "003"]
    assert [x["status"] for x in r["rows"]] == ["available", "on_loan", "not_held"]
    # 소장 목록은 책마다 지역(11, 31)별 1번, bookExist는 소장한 곳 + 지역 모르는 L4만
    assert sorted(holder_calls) == sorted((i, g) for i in ("001", "002", "003") for g in (11, 31)), holder_calls
    assert sorted(exist_calls) == sorted([("L1", "001"), ("L3", "001"), ("L4", "001"),
                                          ("L2", "002"), ("L4", "002"), ("L4", "003")]), exist_calls
    libs = r["rows"][0]["libs"]
    assert [(x["lib_name"], x["has_book"], x["loan_available"]) for x in libs] == \
        [("가 도서관", True, False), ("나 도서관", False, False), ("다 도서관", True, True), ("라 도서관", False, False)]
    # 2쪽: 중복·ISBN 없는 책은 빼고, 소장 목록 조회가 실패한 지역(31)의 L3은 직접 묻다가 실패 → 확인 못 함
    exist_calls.clear()
    r2 = book_search.search_page("책", LIBS, page=2, skip_isbns={"001", "002", "003"})
    assert [x["book"]["isbn13"] for x in r2["rows"]] == ["004"] and r2["rows"][0]["status"] == "unknown"
    assert sorted(exist_calls) == [("L3", "004"), ("L4", "004")], exist_calls
    rows = book_search.sort_rows(r["rows"] + r2["rows"], "책")  # 제목 일치도가 모두 같으면 상태 순
    assert [x["status"] for x in rows] == ["available", "on_loan", "unknown", "not_held"]
    assert book_search.summarize(rows) == {"available": 1, "on_loan": 1, "unknown": 1, "not_held": 1}
    # 도서관 지역을 못 읽으면 모두 직접 묻기
    exist_calls.clear()
    with mock.patch.object(library_store, "library_regions", side_effect=RuntimeError("DB 없음")):
        r3 = book_search.search_page("다음 쪽", LIBS)
    assert len(exist_calls) == 4 and r3["rows"][0]["status"] == "available"
    check_sort()
    print("정리 함수 OK (소장 목록으로 거른 뒤 소장한 곳만 대출 조회, 지역 모름·조회 실패는 직접 조회, 중복 제외, 상태 순)")


def check_sort() -> None:
    tm = book_search.title_match
    assert tm("자본주의", "(EBS 다큐프라임) 자본주의") == 0, "앞의 괄호 말머리는 떼고 비교"
    assert tm("자본주의", "자본주의 :EBS 다큐프라임") == 0, "부제는 빼고 비교"
    assert tm("데이터분석", "데이터 분석의 힘 :그 많은 숫자들은") == 1, "띄어쓰기 무시, 검색어로 시작"
    assert tm("자본주의", "숲속의 자본주의자 =자본주의의 변두리에서") == 2
    assert tm("데이터 분석", "(밑바닥부터 시작하는) 데이터 과학 :데이터 분석을 위한") == 3, "부제에만 있음"
    assert tm("자본주의", "레버리지") == 4

    def row(name, status, loans, libs):
        return {"book": {"bookname": name, "loan_count": str(loans)}, "status": status,
                "libs": [{"has_book": h, "loan_available": a} for h, a in libs]}
    rows = [
        row("숲속의 자본주의자", "available", 900, [(True, True)] * 3),      # 제목 2
        row("자본주의 편의점", "available", 10, [(False, False), (True, True), (False, False)]),  # 제목 1, 2순위 도서관
        row("자본주의 사용설명서", "available", 10, [(True, True), (False, False), (False, False)]),  # 제목 1, 1순위 도서관
        row("자본주의 수업", "available", 500, [(False, False), (False, False), (True, True)]),  # 제목 1, 인기
        row("자본주의 강의", "on_loan", 9999, [(True, False)] * 3),            # 제목 1, 대출 중
        row("자본주의", "on_loan", 1, [(True, False)] * 3),                    # 제목 0
    ]
    order = [r["book"]["bookname"] for r in book_search.sort_rows(rows, "자본주의")]
    assert order == ["자본주의", "자본주의 수업", "자본주의 사용설명서", "자본주의 편의점", "자본주의 강의", "숲속의 자본주의자"], order
    print("정렬 OK (제목 일치 → 대출 가능 여부 → 전국 대출 건수 → 앞 순위 도서관)")


def check_page() -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_search_page.py").run()
    assert not at.exception, at.exception
    assert at.title[0].value == "책 찾기"
    assert not any("곳에서 찾습니다" in c.value for c in at.caption), "안내 문구 없음"
    # 엔터(검색어 입력)로 검색 → 첫 쪽 3권
    at = at.text_input(key="b_q").set_value("책").run()
    assert not at.exception, at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics == {"대출 가능": "1권", "대출 중": "1권"}, metrics  # 소장 안 함은 권수에 없음
    text = "\n".join(m.value for m in at.markdown)
    ok, busy = '<span class="nb-status nb-status-available">대출 가능</span>', '<span class="nb-status nb-status-on_loan">대출 중</span>'
    # v7 디자인: 제목 줄은 제목만, 상태는 아래 줄마다 배지(색 도장) + 도서관 이름
    assert '<strong class="nb-book-title">빌릴 수 있는 책</strong>' in text, "제목은 앞뒤 공백 없이 굵게"
    assert (f'{ok}<span class="nb7-libs"><a class="nb-lib-link" href="https://da.example.kr" target="_blank" '
            'rel="noopener">다 도서관</a></span>') in text, "대출 가능한 도서관은 홈페이지 링크"
    assert f'{busy}<span class="nb7-libs">가 도서관</span>' in text, "대출 중인 도서관은 링크 없이 이름만"
    assert "없는 책" not in text and "소장 안 함" not in text, "소장 안 한 책·도서관은 보이지 않음"
    assert any("제목이 맞는 책 7권 중 전국 대출이 많은 3권" in c.value for c in at.caption)
    # 더 보기 → 2쪽(확인 실패 책), 다시 → 3쪽(다음 쪽 책), 끝나면 버튼 없음
    at = at.button(key="b_more").click().run()
    metrics = {m.label: m.value for m in at.metric}
    assert metrics == {"대출 가능": "1권", "대출 중": "1권", "확인 못 함": "1권"}, metrics
    at = at.button(key="b_more").click().run()
    assert {m.label: m.value for m in at.metric}["대출 가능"] == "2권"
    assert any("7권 중 전국 대출이 많은 5권" in c.value for c in at.caption)
    assert not [b for b in at.button if b.key == "b_more"], "마지막 쪽이면 더 보기 없음"
    # 버튼으로 새 검색 → 처음부터
    at.text_input(key="b_q").set_value("대출 중")
    at = at.button(key="b_search").click().run()
    assert {m.label: m.value for m in at.metric} == {"대출 가능": "0권", "대출 중": "1권"}
    assert not [b for b in at.button if b.key == "b_more"]
    # 찾은 책이 모두 주 이용 도서관에 없으면 안내만
    at = at.text_input(key="b_q").set_value("없는").run()
    assert any("확인한 1권은 주 이용 도서관에 없습니다" in x.value for x in at.info), [x.value for x in at.info]
    assert ">없는 책</strong>" not in "\n".join(m.value for m in at.markdown)
    at = at.text_input(key="b_q").set_value("아무것도").run()
    assert any("검색 결과가 없습니다" in x.value for x in at.info)
    # 메뉴의 '도서 검색'을 다시 누르면 초기 화면 (검색어·결과 지움)
    at = at.text_input(key="b_q").set_value("책").run()
    assert at.metric
    at = at.switch_page("book_search_page.py").run()
    assert not at.exception, at.exception
    assert at.text_input(key="b_q").value == "" and not at.metric and not at.info, "초기 화면"
    assert "b_rows" not in at.session_state, "검색 결과를 지움"
    # 다른 메뉴에 갔다 와도 초기 화면
    at = at.text_input(key="b_q").set_value("책").run()
    at = at.switch_page("settings_page.py").run()
    at = at.switch_page("book_search_page.py").run()
    assert at.text_input(key="b_q").value == "" and not at.metric
    print("메뉴 다시 누르기 OK (검색어·결과를 지우고 초기 화면)")

    # 선호 도서 검색: 관심 키워드(빌릴, 책)로 키워드마다 나눠 찾고, 제외 키워드('실패')·읽은 책(003)은 뺌
    at = at.button(key="b_pref").click().run()
    assert not at.exception, at.exception
    assert {m.label: m.value for m in at.metric} == {"대출 가능": "1권", "대출 중": "1권"}, [(m.label, m.value) for m in at.metric]
    assert any("관심 키워드(빌릴, 책)로 찾은 책" in c.value for c in at.caption), [c.value for c in at.caption]
    text = "\n".join(m.value for m in at.markdown)
    assert ">빌릴 수 있는 책</strong>" in text and ">대출 중인 책</strong>" in text
    assert "확인 실패 책" not in text and ">없는 책</strong>" not in text
    assert [b for b in at.button if b.key == "b_more"], "키워드 중 하나라도 다음 쪽이 있으면 더 보기"
    at = at.button(key="b_more").click().run()  # 2쪽은 읽은 책·제외 책뿐 → 그대로
    assert {m.label: m.value for m in at.metric}["대출 가능"] == "1권"
    with mock.patch.object(profile_store, "load_profile", return_value={**PROFILE, "interests": {"keywords": []}}):
        at = at.run()  # 화면이 그 프로필을 읽은 뒤 버튼을 누름
        at = at.button(key="b_pref").click().run()
        assert any("관심 키워드가 없습니다" in e.value for e in at.error)
    print("선호 도서 검색 OK (관심 키워드로 같은 방식, 제외 조건·읽은 책 빼기, 더 보기, 키워드 없음 안내)")
    print("도서 검색 페이지 OK (엔터·버튼 검색, 상태별 권수, 도서관별 상태, 더 보기로 덧붙이기, 결과 없음)")

    with mock.patch.object(profile_store, "load_profile", return_value={**PROFILE, "libraries": []}):
        at = AppTest.from_file(APP, default_timeout=60)
        at.run()
        at = at.switch_page("book_search_page.py").run()
        assert any("주 이용 도서관이 없습니다" in x.value for x in at.info)
    print("주 이용 도서관이 없을 때 안내 OK")


def fav_keys(at) -> list[str]:
    return sorted(b.key for b in at.button if b.key and b.key.startswith("b_fav_"))


def check_favorites() -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_search_page.py").run()
    at = at.text_input(key="b_q").set_value("책").run()
    assert fav_keys(at) == ["b_fav_off_001", "b_fav_off_002"], fav_keys(at)  # 책 카드마다 제목 줄 오른쪽 끝
    at = at.button(key="b_fav_off_001").click().run()
    assert not at.exception, at.exception
    assert [b["isbn13"] for b in PROFILE["wishlist"]] == ["001"]
    added = PROFILE["wishlist"][0]
    assert added["title"] == "빌릴 수 있는 책" and added["added_on"] and added["authors"] == "병", added
    assert fav_keys(at) == ["b_fav_off_002", "b_fav_on_001"], "누르면 선택된 모양(b_fav_on_)으로, 결과는 그대로"
    assert at.metric, "즐겨찾기를 눌러도 검색 결과가 초기화되지 않음"
    print("책 카드 즐겨찾기 OK (제목 줄 오른쪽 버튼, 누르면 프로필 wishlist에 저장·선택 모양, 결과 유지)")

    # 즐겨찾기 메뉴: 주 이용 도서관별 상태. 어디에도 없는 책도 즐겨찾기면 보여 줌
    PROFILE["wishlist"].append({"isbn13": "003", "title": "없는 책"})
    at = at.switch_page("favorites_page.py").run()
    assert not at.exception, at.exception
    assert at.title[0].value == "내 책장"
    metrics = {m.label: m.value for m in at.metric}
    assert metrics == {"대출 가능": "1권", "대출 중": "0권", "소장 안 함": "1권"}, metrics
    text = "\n".join(m.value for m in at.markdown)
    # v7 디자인: 내 책장은 표지 격자 (표지 → 제목 → 상태별 도서관: 배지 + 이름, 대출 가능한 곳은 홈페이지 링크)
    assert '>빌릴 수 있는 책</strong>' in text and '<span class="nb-status nb-status-available">' in text
    assert 'href="https://da.example.kr"' in text, "내 책장에서도 대출 가능한 도서관은 홈페이지 링크"
    assert '>없는 책</strong>' in text and '<span class="nb-status nb-status-not_held">' in text
    assert fav_keys(at) == ["b_fav_on_001", "b_fav_on_003"]
    # 해제해도 이 화면에서는 카드가 남고 버튼만 '선택 안 됨', 권수 요약에서는 빠짐
    at = at.button(key="b_fav_on_003").click().run()
    assert [b["isbn13"] for b in PROFILE["wishlist"]] == ["001"]
    assert fav_keys(at) == ["b_fav_off_003", "b_fav_on_001"], fav_keys(at)
    assert ">없는 책</strong>" in "\n".join(m.value for m in at.markdown), "해제한 책도 화면에 남음"
    assert {m.label: m.value for m in at.metric} == {"대출 가능": "1권", "대출 중": "0권"}
    # 다시 누르면 되돌림
    at = at.button(key="b_fav_off_003").click().run()
    assert [b["isbn13"] for b in PROFILE["wishlist"]] == ["001", "003"] and fav_keys(at) == ["b_fav_on_001", "b_fav_on_003"]
    at = at.button(key="b_fav_on_001").click().run()
    at = at.button(key="b_fav_on_003").click().run()
    assert fav_keys(at) == ["b_fav_off_001", "b_fav_off_003"] and not PROFILE["wishlist"]
    # 메뉴로 다시 들어오면 그때의 즐겨찾기만
    at = at.switch_page("favorites_page.py").run()
    assert any("내 책장에 담은 책이 없습니다" in x.value for x in at.info)
    print("즐겨찾기 메뉴 OK (도서관별 상태·권수 요약, 소장 안 함도 표시, 해제해도 화면에 남고 다시 누르면 되돌림)")


def calls() -> int:
    return len(exist_calls) + len(holder_calls) + len(detail_calls)


def info_text(at) -> str:
    return "\n".join(m.value for m in at.markdown)


def check_book_top() -> None:
    """U-11 Step 2: 도서 정보 윗부분 (표지·제목·서지·내 책장 표시), 정보나루 호출 횟수."""
    PROFILE["wishlist"] = []
    detail_calls.clear()  # 앞의 check_book_page(주소로 바로 열기)에서 부른 것
    # 1) 검색에서 (표지 있음, 즐겨찾기 안 됨): 큰 표지 그림, 제목·지은이, 담기 버튼 → 누르면 표시. 상세 호출 0번
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_search_page.py").run()
    at = at.text_input(key="b_q").set_value("정보 페이지").run()
    before = calls()
    at = at.button(key="b_open_cover_0").click().run()
    assert not at.exception, at.exception
    text = info_text(at)
    assert '<div class="nb-bookinfo-cover"><img class="nb-book-cover" src="https://image.example.kr/cover.jpg"' in text, text
    assert '<p class="nb-bookinfo-meta">정</p>' in text, "검색 결과의 지은이 (출판사·연도는 없어도 상세를 부르지 않음)"
    assert "내 책장에 담긴 책" not in text and [b for b in at.button if b.key == "bk_fav_add"]
    at = at.button(key="bk_fav_add").click().run()
    assert not at.exception, at.exception
    assert [b["isbn13"] for b in PROFILE["wishlist"]] == [INFO_ISBN]
    saved = PROFILE["wishlist"][0]
    assert saved["title"] == "정보 페이지 시험" and "bookImageURL" not in saved, "표지 주소는 저장하지 않음"
    assert "내 책장에 담긴 책" in info_text(at) and not [b for b in at.button if b.key == "bk_fav_add"], "같은 자리가 표시로"
    assert at.session_state["b_profile"]["wishlist"] == PROFILE["wishlist"]
    assert calls() == before, ("검색에서 넘어오면 정보나루 0번", detail_calls)
    # 뒤로 → 검색 결과 그대로, 카드의 즐겨찾기 버튼도 선택됨
    at = at.button(key="bk_back_btn").click().run()
    assert at.title[0].value == "책 찾기" and fav_keys(at) == [f"b_fav_on_{INFO_ISBN}"], fav_keys(at)
    # 2) 즐겨찾기에서 (표지 없음, 즐겨찾기 됨): 테마 빈 표지에 제목, 표시
    at = at.switch_page("favorites_page.py").run()
    at = at.button(key="b_open_title_0").click().run()
    text = info_text(at)
    assert '<div class="nb-bookinfo-cover"><div class="nb-book-cover nb-book-cover-none nb-cover-v3" aria-hidden="true"><span>정보 페이지 시험</span>' in text, text
    assert "내 책장에 담긴 책" in text and not detail_calls, "즐겨찾기에서 와도 상세 0번 (즐겨찾기 화면 자체의 대출 조회는 기존 동작)"
    print("도서 정보 윗부분 OK (검색: 표지 그림·담기 버튼 → 표시, 표지 주소 저장 안 함 / 즐겨찾기: 빈 표지·표시, 정보나루 0번)")

    # 3) 주소로 바로 (프로필에 제목뿐): 빠진 서지를 상세 1번으로 채움, 다시 그려도 더 묻지 않음
    PROFILE["wishlist"] = [{"isbn13": INFO_ISBN, "title": "정보 페이지 시험"}]
    detail_calls.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_page.py")
    at.query_params["isbn"] = INFO_ISBN
    at = at.run()
    assert not at.exception, at.exception
    text = info_text(at)
    assert '<p class="nb-bookinfo-meta">정 지음 · 시험출판 · 2024</p>' in text, text
    assert ">정보 페이지 시험</h2>" in text and "nb-book-cover-none" in text and "내 책장에 담긴 책" in text
    at = at.run()
    assert detail_calls == [INFO_ISBN], ("주소로 바로 열면 상세 1번 이하", detail_calls)
    # 4) 주소로 바로 (프로필에 없음): 제목까지 상세로, 담기 버튼 → 표시
    PROFILE["wishlist"] = []
    detail_calls.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_page.py")
    at.query_params["isbn"] = INFO_ISBN
    at = at.run()
    assert ">정보 페이지 시험</h2>" in info_text(at), "상세 제목(끝 공백 없이)"
    at = at.button(key="bk_fav_add").click().run()
    assert PROFILE["wishlist"][0]["publisher"] == "시험출판" and "내 책장에 담긴 책" in info_text(at)
    assert detail_calls == [INFO_ISBN], detail_calls
    # 5) 프로필에 서지가 다 있으면 0번, 상세가 실패해도 화면은 뜸 (제목 정보 없음, 다시 묻지 않음)
    PROFILE["wishlist"] = [{"isbn13": INFO_ISBN, "title": "정보 페이지 시험", "authors": "정",
                            "publisher": "시험출판", "publication_year": "2024"}]
    detail_calls.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_page.py")
    at.query_params["isbn"] = INFO_ISBN
    at = at.run()
    assert detail_calls == [] and '<p class="nb-bookinfo-meta">정 · 시험출판 · 2024</p>' in info_text(at)
    PROFILE["wishlist"] = []
    with mock.patch.object(library_api, "book_detail", side_effect=library_api.LibraryAPIError("가짜 실패")) as failed:
        at = AppTest.from_file(APP, default_timeout=60)
        at.run()
        at = at.switch_page("book_page.py")
        at.query_params["isbn"] = INFO_ISBN
        at = at.run().run()
        assert not at.exception, at.exception
        assert "제목 정보 없음</h2>" in info_text(at) and failed.call_count == 1
    # 6) 즐겨찾기 저장 실패 → 이 페이지에 오류, 표시로 바뀌지 않음
    with mock.patch.object(profile_store, "add_book", side_effect=RuntimeError("DB 없음")):
        at = at.button(key="bk_fav_add").click().run()
        assert any("즐겨찾기 저장 실패" in e.value for e in at.error) and "b_error" not in at.session_state
        assert [b for b in at.button if b.key == "bk_fav_add"]
    print("주소로 바로 열기 OK (빠진 서지만 상세 1번, 다시 그려도 그대로, 서지가 다 있으면 0번, 상세 실패·저장 실패 안내)")


def open_direct(isbn: str):
    """새 세션으로 /book?isbn=<isbn> (주소로 바로 열기)."""
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_page.py")
    at.query_params["isbn"] = isbn
    at = at.run()
    assert not at.exception, at.exception
    return at


def lib_calls() -> int:
    return len(exist_calls) + len(holder_calls)


def check_book_libs() -> None:
    """U-11 Step 3: 도서 정보 아랫부분 주 이용 도서관 목록 (상태·거리·홈페이지·전날 기준 안내), 정보나루 호출 수."""
    from nextbook import nearby
    from nextbook.ui import book_info
    PROFILE["wishlist"] = []
    ok, busy = '<span class="nb-status nb-status-available">대출 가능</span>', '<span class="nb-status nb-status-on_loan">대출 중</span>'
    unknown = '<span class="nb-status nb-status-unknown">확인 못 함</span>'
    # 1) 도서 검색에서 같은 책을 찾을 때의 호출 수 → 책 카드를 눌러 들어오면 0번 더
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_search_page.py").run()
    start = lib_calls()
    at = at.text_input(key="b_q").set_value("도서관 상태").run()
    search_cost = lib_calls() - start
    assert search_cost == 6, ("지역 2곳 소장 목록 + 소장한 L1·L2·L3 bookExist + 지역 모름 L4", search_cost)
    before = lib_calls()
    with mock.patch.object(library_store, "library_points", return_value=POINTS), \
         mock.patch.object(profile_store, "load_profile", side_effect=lambda *a, **k: {**PROFILE, "home_point": POINT}):
        at = at.button(key="b_open_title_0").click().run()
        assert not at.exception, at.exception
        text = info_text(at)
        assert '<h3 class="nb-bookinfo-libs-title">주 이용 도서관</h3>' in text
        # 우선순위 순 L1 → L2 → L3, 소장 안 한 L4는 빠짐
        i1, i2, i3 = text.find(">가 도서관</span>"), text.find(">나 도서관</span>"), text.find(">다 도서관</a>")
        assert -1 < i1 < i2 < i3, (i1, i2, i3, text)
        assert "라 도서관" not in text and "소장 안 함" not in text
        km1 = nearby.distance_km(POINT["lat"], POINT["lon"], *POINTS["L1"])
        km2 = nearby.distance_km(POINT["lat"], POINT["lon"], *POINTS["L2"])
        assert (f'<div class="nb-bookinfo-lib nb-bookinfo-lib-available"><div class="nb-bookinfo-lib-text">'
                f'<span class="nb-bookinfo-lib-name">가 도서관</span><span class="nb-bookinfo-lib-dist">{km1:.1f}km</span></div>{ok}</div>') in text, text
        assert f'나 도서관</span><span class="nb-bookinfo-lib-dist">{km2:.1f}km</span></div>{busy}' in text
        assert ('<span class="nb-bookinfo-lib-name"><a class="nb-lib-link" href="https://da.example.kr" target="_blank" '
                f'rel="noopener">다 도서관</a></span></div>{unknown}') in text, "홈페이지 새 탭 링크, 좌표 없으면 거리만 숨김"
        assert f'<p class="nb-bookinfo-libs-note">{book_info.LIBS_NOTE}</p>' in text
        assert lib_calls() == before, ("책 카드에서 들어오면 도서관 조회 0번 더", lib_calls() - before)
        # 담기 버튼으로 다시 그려도 다시 묻지 않음
        at = at.button(key="bk_fav_add").click().run()
        assert lib_calls() == before and "내 책장에 담긴 책" in info_text(at)
    print(f"주 이용 도서관 목록 OK (우선순위 순 대출 가능·대출 중·확인 못 함, 소장 안 함 빠짐, 거리 {km1:.1f}·{km2:.1f}km, "
          f"홈페이지 새 탭, 전날 기준 안내 / 도서 검색 {search_cost}번, 카드에서 들어오면 0번 더)")

    # 2) 주소로 바로: 도서 검색에서 그 책 한 권을 확인할 때와 같은 수, 다시 그려도 더 묻지 않음. 기준점 없음 → 거리 숨김
    PROFILE["wishlist"] = []
    before = lib_calls()
    with mock.patch.object(library_store, "library_points", return_value=POINTS) as points:
        at = open_direct(LIBS_ISBN)
        direct_cost = lib_calls() - before
        assert direct_cost == search_cost, (direct_cost, search_cost)
        text = info_text(at)
        assert ok in text and busy in text and unknown in text and "nb-bookinfo-lib-dist" not in text, "기준점 없음 → 거리만 숨김"
        assert not points.called, "기준점이 없으면 좌표도 읽지 않음"
        at = at.run()
        assert lib_calls() - before == direct_cost
    # 좌표를 못 읽어도 거리만 숨기고 목록은 그대로
    with mock.patch.object(library_store, "library_points", side_effect=RuntimeError("DB 없음")), \
         mock.patch.object(profile_store, "load_profile", return_value={**PROFILE, "home_point": POINT}):
        at = open_direct(LIBS_ISBN)
        text = info_text(at)
        assert ok in text and "nb-bookinfo-lib-dist" not in text
    print(f"주소로 바로 열기 OK (도서관 조회 {direct_cost}번 = 도서 검색과 같음, 다시 그려도 그대로, 기준점·좌표 없으면 거리만 숨김)")

    # 3) 모두 소장 안 함 → 안내 문구, 도장 없음. 전날 기준 안내는 그대로
    at = open_direct(NONE_ISBN)
    text = info_text(at)
    assert f'<p class="nb-bookinfo-libs-none">{book_info.NONE_HELD}</p>' in text and "nb-bookinfo-lib " not in text, text
    assert "nb-status" not in text and book_info.LIBS_NOTE in text
    # 4) 대출 가능 한 곳뿐 (INFO_ISBN: L1만 소장)
    at = open_direct(INFO_ISBN)
    text = info_text(at)
    assert ok in text and busy not in text and unknown not in text and "나 도서관" not in text
    # 5) 주 이용 도서관이 없음 / 프로필 못 읽음 → 안내, 조회 0번
    before = lib_calls()
    with mock.patch.object(profile_store, "load_profile", return_value={**PROFILE, "libraries": []}):
        at = open_direct(LIBS_ISBN)
        assert any("주 이용 도서관이 없습니다" in x.value for x in at.info)
    with mock.patch.object(profile_store, "load_profile", side_effect=RuntimeError("DB 없음")):
        at = open_direct(LIBS_ISBN)
        assert any("프로필을 불러오지 못해" in x.value for x in at.info)
    assert lib_calls() == before
    print("모두 소장 안 함 안내·대출 가능만·주 이용 도서관 없음·프로필 못 읽음 OK")


def check_book_page() -> None:
    """U-11: 책 카드 표지·제목 → 도서 정보(?isbn=) → 뒤로 → 같은 결과 (다시 검색하지 않음). 즐겨찾기도 같음. 주소로 바로 열기."""
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_search_page.py").run()
    at = at.text_input(key="b_q").set_value("정보 페이지").run()
    keys = sorted(b.key for b in at.button if b.key and b.key.startswith("b_open_"))
    assert keys == ["b_open_cover_0", "b_open_title_0"], keys
    text = "\n".join(m.value for m in at.markdown)
    assert 'class="nb-book-title">정보 페이지 시험</strong>' in text and 'src="https://image.example.kr/cover.jpg"' in text
    before = calls()
    for kind in ("title", "cover"):
        at = at.button(key=f"b_open_{kind}_0").click().run()
        assert not at.exception, at.exception
        assert at.title[0].value == "도서 정보", [t.value for t in at.title]
        assert at.query_params.get("isbn") in (INFO_ISBN, [INFO_ISBN]), at.query_params
        assert at.session_state["bk_book"]["bookImageURL"] == "http://image.example.kr/cover.jpg", "표지 주소도 넘김"
        text = "\n".join(m.value for m in at.markdown)
        assert ">정보 페이지 시험</h2>" in text and f"ISBN {INFO_ISBN}" in text, text
        at = at.button(key="bk_back_btn").click().run()
        assert not at.exception, at.exception
        assert at.title[0].value == "책 찾기"
        assert at.text_input(key="b_q").value == "정보 페이지", "검색어도 그대로"
        assert {m.label: m.value for m in at.metric} == {"대출 가능": "1권", "대출 중": "0권"}, "같은 결과"
        assert ">정보 페이지 시험</strong>" in "\n".join(m.value for m in at.markdown)
    assert calls() == before, "도서 정보 페이지·뒤로는 정보나루를 다시 부르지 않음"
    # 뒤로 돌아온 뒤에도 메뉴로 다시 들어오면 초기 화면 (기존 규칙 그대로)
    at = at.switch_page("book_search_page.py").run()
    assert at.text_input(key="b_q").value == "" and not at.metric
    print("도서 검색 → 도서 정보 → 뒤로 OK (표지·제목 모두, 검색어·결과 그대로, 다시 검색 안 함, 정보나루 호출 0번)")

    # 즐겨찾기에서: 즐겨찾기 화면으로 돌아옴
    PROFILE["wishlist"] = [{"isbn13": INFO_ISBN, "title": "정보 페이지 시험"}]
    at = at.switch_page("favorites_page.py").run()
    at = at.button(key="b_open_title_0").click().run()
    assert not at.exception, at.exception
    assert at.title[0].value == "도서 정보" and f"ISBN {INFO_ISBN}" in "\n".join(m.value for m in at.markdown)
    at = at.button(key="bk_back_btn").click().run()
    assert at.title[0].value == "내 책장" and fav_keys(at) == [f"b_fav_on_{INFO_ISBN}"]
    print("즐겨찾기 → 도서 정보 → 뒤로 OK")

    # 주소로 바로 열기(새 세션 = 새로고침): 제목은 프로필 즐겨찾기에서, 뒤로는 도서 검색(초기 화면)
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["isbn"] = INFO_ISBN
    at.run()
    at = at.switch_page("book_page.py")
    at.query_params["isbn"] = INFO_ISBN
    at = at.run()
    assert not at.exception, at.exception
    assert at.title[0].value == "도서 정보"
    text = "\n".join(m.value for m in at.markdown)
    assert ">정보 페이지 시험</h2>" in text and f"ISBN {INFO_ISBN}" in text, text
    at = at.button(key="bk_back_btn").click().run()
    assert at.title[0].value == "책 찾기" and not at.metric
    PROFILE["wishlist"] = []
    for bad in (None, "12345", "97889662624x2"):
        at = AppTest.from_file(APP, default_timeout=60)
        at.run()
        at = at.switch_page("book_page.py")
        if bad:
            at.query_params["isbn"] = bad
        at = at.run()
        assert not at.exception, at.exception
        assert any("ISBN13" in x.value for x in at.info), [x.value for x in at.info]
        at = at.button(key="bk_to_search").click().run()
        assert at.title[0].value == "책 찾기"
    print("주소로 바로 열기 OK (/book?isbn=, 뒤로는 도서 검색, ISBN 없음·잘못됨은 안내 + 도서 검색 버튼)")


def main() -> None:
    db.migrate()
    try:
        with mock.patch.object(book_search, "PAGE_SIZE", 3), \
             mock.patch.object(library_api, "search_books_page", fake_search_books_page), \
             mock.patch.object(library_api, "libraries_holding_book", fake_holding), \
             mock.patch.object(library_api, "book_exists", fake_book_exists), \
             mock.patch.object(library_api, "book_detail", fake_book_detail), \
             mock.patch.object(library_store, "library_regions", return_value=REGIONS), \
             mock.patch.object(library_store, "library_homepages", return_value=HOMEPAGES), \
             mock.patch.object(profile_store, "load_profile", return_value=PROFILE), \
             mock.patch.object(profile_store, "add_book", fake_add_book), \
             mock.patch.object(profile_store, "remove_book", fake_remove_book), \
             mock.patch.object(requests, "get", no_http), \
             mock.patch.object(requests, "post", no_http):
            check_function()
            check_page()
            check_favorites()
            check_book_page()
            check_book_top()
            check_book_libs()
        assert not http_calls, http_calls
        print("외부 호출 0번")
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')


if __name__ == "__main__":
    main()
