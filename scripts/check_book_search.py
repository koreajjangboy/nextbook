"""도서 검색 페이지를 검사한다: 책 이름 검색 → 주 이용 도서관 전체의 대출 가능·대출 중·소장 안 함 정리.

정보나루(search_books·book_exists)는 가짜 함수로 바꾸고, 프로필도 가짜를 쓴다. 외부 호출은 0번.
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

from nextbook import db, library_api, profile_store  # noqa: E402
from nextbook.ui import book_search  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")
LIBS = [{"lib_code": "L1", "lib_name": "가 도서관", "priority": 1},
        {"lib_code": "L2", "lib_name": "나 도서관", "priority": 2},
        {"lib_code": "L3", "lib_name": "다 도서관", "priority": 3}]
PROFILE = {"user_id": "demo", "libraries": LIBS, "ui_theme": "manuscript"}
BOOKS = [
    {"bookname": "없는 책", "authors": "갑", "publisher": "출판1", "publication_year": "2020", "isbn13": "9790000000001"},
    {"bookname": "대출 중인 책", "authors": "을", "isbn13": "9790000000002"},
    {"bookname": "빌릴 수 있는 책", "authors": "병", "isbn13": "9790000000003"},
    {"bookname": "빌릴 수 있는 책(중복)", "isbn13": "9790000000003"},
    {"bookname": "ISBN 없는 책", "isbn13": ""},
    {"bookname": "확인 실패 책", "isbn13": "9790000000004"},
]
# (도서관, ISBN) → (소장, 대출 가능). 없으면 소장 안 함. "fail"이면 조회 실패
STATE = {
    ("L2", "9790000000002"): (True, False), ("L3", "9790000000002"): (True, False),
    ("L1", "9790000000003"): (True, False), ("L3", "9790000000003"): (True, True),
    ("L1", "9790000000004"): "fail", ("L2", "9790000000004"): (False, False),
}
http_calls: list[str] = []
book_calls: list[tuple] = []


def no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def fake_search_books(title=None, page_size=10, **kwargs):
    return [b for b in BOOKS if title in b["bookname"] or title == "책"][:page_size]


def fake_book_exists(lib_code, isbn13):
    book_calls.append((lib_code, isbn13))
    state = STATE.get((lib_code, isbn13), (False, False))
    if state == "fail":
        raise library_api.LibraryAPIError("가짜 실패")
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": state[0], "loan_available": state[1]}


def check_function() -> None:
    r = book_search.search_in_libraries("책", LIBS)
    names = [x["book"]["bookname"] for x in r["books"]]
    assert names == ["빌릴 수 있는 책", "대출 중인 책", "확인 실패 책", "없는 책"], names  # 상태 순, 중복·ISBN 없음 뺌
    assert r["counts"] == {"available": 1, "on_loan": 1, "unknown": 1, "not_held": 1}, r["counts"]
    assert r["library_count"] == 3 and len(book_calls) == 4 * 3, "책 4권 × 도서관 3곳"
    avail = r["books"][0]["libs"]
    assert [(x["lib_name"], x["has_book"], x["loan_available"]) for x in avail] == \
        [("가 도서관", True, False), ("나 도서관", False, False), ("다 도서관", True, True)], "우선순위 순"
    assert book_search.book_status([{"has_book": None, "loan_available": False}]) == "unknown"
    print("정리 함수 OK (상태: 대출 가능·대출 중·확인 못 함·소장 안 함, 중복·ISBN 없는 책 제외, 도서관 우선순위 순)")


def check_page() -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at = at.switch_page("book_search_page.py").run()
    assert not at.exception, at.exception
    assert at.title[0].value == "도서 검색"
    assert any("3곳" in c.value for c in at.caption)
    # 엔터(검색어 입력)로 검색
    at = at.text_input(key="b_q").set_value("책").run()
    assert not at.exception, at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics == {"대출 가능": "1권", "대출 중": "1권", "확인 못 함": "1권", "소장 안 함": "1권"}, metrics
    text = "\n".join(m.value for m in at.markdown)
    assert "**빌릴 수 있는 책** — 대출 가능" in text and "대출 가능: 다 도서관" in text and "대출 중: 가 도서관" in text
    assert "대출 중: 나 도서관, 다 도서관" in text and "확인 못 함: 가 도서관" in text, text
    # 버튼으로 다른 검색 → '확인 못 함'이 없으면 그 칸은 보이지 않음
    at.text_input(key="b_q").set_value("빌릴 수 있는")
    at = at.button(key="b_search").click().run()
    assert [m.label for m in at.metric] == ["대출 가능", "대출 중", "소장 안 함"], [m.label for m in at.metric]
    at = at.text_input(key="b_q").set_value("아무것도").run()
    assert any("검색 결과가 없습니다" in x.value for x in at.info)
    print("도서 검색 페이지 OK (엔터·버튼 검색, 상태별 권수, 책마다 도서관별 상태, 결과 없음)")

    with mock.patch.object(profile_store, "load_profile", return_value={**PROFILE, "libraries": []}):
        at = AppTest.from_file(APP, default_timeout=60)
        at.run()
        at = at.switch_page("book_search_page.py").run()
        assert any("주 이용 도서관이 없습니다" in x.value for x in at.info)
    print("주 이용 도서관이 없을 때 안내 OK")


def main() -> None:
    db.migrate()
    try:
        with mock.patch.object(library_api, "search_books", fake_search_books), \
             mock.patch.object(library_api, "book_exists", fake_book_exists), \
             mock.patch.object(profile_store, "load_profile", return_value=PROFILE), \
             mock.patch.object(requests, "get", no_http), \
             mock.patch.object(requests, "post", no_http):
            check_function()
            check_page()
        assert not http_calls, http_calls
        print("외부 호출 0번")
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')


if __name__ == "__main__":
    main()
