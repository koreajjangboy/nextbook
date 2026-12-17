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
]
HOLDERS = {  # (ISBN, 지역) → 소장 도서관. "fail"이면 조회 실패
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
}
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
    assert at.title[0].value == "도서 검색"
    assert not any("곳에서 찾습니다" in c.value for c in at.caption), "안내 문구 없음"
    # 엔터(검색어 입력)로 검색 → 첫 쪽 3권
    at = at.text_input(key="b_q").set_value("책").run()
    assert not at.exception, at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics == {"대출 가능": "1권", "대출 중": "1권"}, metrics  # 소장 안 함은 권수에 없음
    text = "\n".join(m.value for m in at.markdown)
    ok, busy = '<span class="nb-status nb-status-available">대출 가능</span>', '<span class="nb-status nb-status-on_loan">대출 중</span>'
    assert f'<strong class="nb-book-title">빌릴 수 있는 책</strong> {ok}' in text, "제목은 앞뒤 공백 없이 굵게, 상태는 색 도장"
    assert f'{ok} <a class="nb-lib-link" href="https://da.example.kr" target="_blank" rel="noopener">다 도서관</a>' in text, \
        "대출 가능한 도서관은 홈페이지 링크"
    assert f"{busy} 가 도서관" in text, "대출 중인 도서관은 링크 없이 이름만"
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
    assert at.title[0].value == "즐겨찾기"
    metrics = {m.label: m.value for m in at.metric}
    assert metrics == {"대출 가능": "1권", "대출 중": "0권", "소장 안 함": "1권"}, metrics
    text = "\n".join(m.value for m in at.markdown)
    assert '>빌릴 수 있는 책</strong> <span class="nb-status nb-status-available">' in text
    assert 'href="https://da.example.kr"' in text and '>없는 책</strong> <span class="nb-status nb-status-not_held">' in text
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
    assert any("즐겨찾기한 책이 없습니다" in x.value for x in at.info)
    print("즐겨찾기 메뉴 OK (도서관별 상태·권수 요약, 소장 안 함도 표시, 해제해도 화면에 남고 다시 누르면 되돌림)")


def main() -> None:
    db.migrate()
    try:
        with mock.patch.object(book_search, "PAGE_SIZE", 3), \
             mock.patch.object(library_api, "search_books_page", fake_search_books_page), \
             mock.patch.object(library_api, "libraries_holding_book", fake_holding), \
             mock.patch.object(library_api, "book_exists", fake_book_exists), \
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
        assert not http_calls, http_calls
        print("외부 호출 0번")
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')


if __name__ == "__main__":
    main()
