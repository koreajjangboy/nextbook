"""도서관 목록 DB 저장(월 1회 갱신)과 API별 캐시 유효 기간을 검사한다.

정보나루 HTTP 응답은 가짜로 대체하고, 임시 DB 스키마와 임시 캐시 폴더만 쓴다 (실제 호출 0건).
실행: uv run python scripts/check_library_store.py
"""

import json
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.stdout.reconfigure(errors="replace")

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

import requests  # noqa: E402

from nextbook import db, library_api, library_store  # noqa: E402

TEST_CACHE = Path(tempfile.mkdtemp(prefix="nextbook_cache_"))

# 전국 목록 153곳 (페이지 2개): 서울 150곳, 경기 2곳, 주소 없는 도서관 1곳(코드 앞자리로 경기로 추정)
# 지역은 주소로 정한다. 전남광주통합특별시는 광주 구와 전남 시·군으로 나눠지는지도 본다.
LIBS = ([(f"11{i:04d}", f"서울 도서관 {i}", "서울특별시 종로구", 37.5 + i / 10000, 127.0) for i in range(147)]
        + [("310001", "경기 중앙도서관", "경기도 수원시", 37.3, 127.1),
           ("310002", "경기 작은 도서관", "경기도 성남시", 37.31, 127.11),
           ("310003", "주소없는도서관", "-", None, None),
           ("240001", "광산 도서관", "전남광주통합특별시 광산구", 35.1, 126.8),
           ("360001", "순천 도서관", "전남광주통합특별시 순천시", 34.9, 127.5),
           ("990001", "어딘지 모를 도서관", "", None, None)])
# 신착 45건: 하루 5건씩 12/16부터 거꾸로 (9일치)
ARRIVALS = [(i, f"2026-12-{16 - i // 5:02d}") for i in range(45)]
calls: list[tuple[str, dict]] = []
empty_pages: dict[tuple, int] = {}  # (페이지, 크기) → 남은 빈 응답 횟수
always_empty = False


class Resp:
    def __init__(self, body): self.body = body
    def raise_for_status(self): pass
    def json(self): return json.loads(self.text)
    @property
    def text(self): return "" if self.body is None else json.dumps({"response": self.body}, ensure_ascii=False)


def fake_get(url, params, timeout):
    endpoint = url.rsplit("/", 1)[-1]
    calls.append((endpoint, {k: v for k, v in params.items() if k != "authKey"}))
    if endpoint == "libSrch":
        assert "region" not in params, "도서관 목록은 지역별로 받지 않음"
        page, size = params["pageNo"], params["pageSize"]
        if always_empty or empty_pages.get((page, size), 0) > 0:
            if (page, size) in empty_pages:
                empty_pages[(page, size)] -= 1
            return Resp(None)
        chunk = LIBS[(page - 1) * size: page * size]
        return Resp({"numFound": len(LIBS), "libs": [
            {"lib": {"libCode": c, "libName": n, "address": a,
                     "latitude": "" if la is None else str(la), "longitude": "" if lo is None else str(lo)}}
            for c, n, a, la, lo in chunk]})
    if endpoint == "bookExist":
        return Resp({"result": {"hasBook": "Y", "loanAvailable": "Y"}})
    if endpoint == "srchDtlList":
        return Resp({"detail": [{"book": {"bookname": "책", "isbn13": params["isbn13"]}}]})
    if endpoint == "newArrivalBook":
        if params["libCode"] == "111020":
            return Resp({"error": "도서관 코드를 확인하시기 바랍니다.", "errCode": "libCodeErr"})
        if params["libCode"] == "111314":  # 서울도서관처럼 도서관 유형이 신착 대상이 아님
            return Resp({"error": "도서관 유형을 확인하시기 바랍니다.", "errCode": "libTypeErr"})
        if params["libCode"] == "119999":  # 조회 실패 (네트워크)
            raise requests.ConnectionError("연결 실패")
        page = params["pageNo"]  # 실제처럼 pageSize와 상관없이 10건씩, 등록일 최신순
        chunk = ARRIVALS[(page - 1) * 10: page * 10]
        return Resp({"numFound": len(ARRIVALS), "docs": [
            {"doc": {"isbn13": f"97900000{i:05d}", "bookname": f"신착 {i}", "reg_date": d}} for i, d in chunk]})
    raise AssertionError(f"예상하지 못한 호출: {endpoint}")


def count(endpoint: str) -> int:
    return sum(1 for e, _ in calls if e == endpoint)


def expire() -> None:
    with db.connect() as conn:
        conn.execute("UPDATE libraries SET synced_at = now() - interval '31 days'")


def check_library_store() -> None:
    # 1) 처음 쓰면 자동으로 받아 DB에 저장 (전국 목록 100건씩 2번)
    libs = library_store.all_libraries()
    assert len(libs) == 153, len(libs)
    assert count("libSrch") == 2, calls
    regions = library_store.library_regions()
    assert regions["110000"] == 11 and regions["310001"] == 31
    assert regions["240001"] == 24 and regions["360001"] == 36, "전남광주통합특별시 구분"
    assert regions["310003"] == 31, "주소가 없으면 코드 앞자리가 같은 도서관의 지역"
    assert "990001" not in regions, "지역을 모르면 비워 둠"
    print("처음 사용 시 자동 저장 OK (153곳, 호출 2번, 주소로 지역 결정)")

    # 2) 그다음부터는 API를 부르지 않음
    assert len(library_store.all_libraries()) == 153
    found = library_store.find_libraries_by_name("경기 중앙")
    assert [x["lib_code"] for x in found] == ["310001"] and found[0]["region"] == "경기", found
    assert library_store.find_libraries_by_name("경기도서관") == []
    assert len(library_store.find_libraries_by_name("서울도서관1", limit=5)) == 5  # 띄어쓰기 무시
    assert library_store.find_libraries_by_name("  ") == []
    assert count("libSrch") == 2
    print("DB에서 조회 OK (목록·지역·이름 검색, 추가 호출 0번)")

    # 3) 30일이 지나면 다시 받음. 빈 응답 페이지는 10건 단위로 나눠 받음
    #    (지난 캐시가 있으면 그 페이지는 캐시로 대신 답하므로, 캐시가 없는 상황으로 확인)
    for f in (TEST_CACHE / "libSrch").glob("*.json"):
        f.unlink()
    expire()
    del LIBS[148]  # 310002가 목록에서 빠짐 → 지워져야 함
    empty_pages[(2, 100)] = 3  # 2페이지(100건)는 3번 모두 빈 응답 → 10건씩
    before = count("libSrch")
    assert len(library_store.all_libraries()) == 152
    used = count("libSrch") - before
    assert used == 1 + 3 + 6, used  # 1페이지 1번 + 2페이지 3번 시도 + 10건 페이지 6개(101~152)
    assert "310002" not in library_store.library_regions()
    print(f"30일 경과 시 갱신 OK (빠진 도서관 삭제, 빈 페이지는 10건씩, 호출 {used}번)")

    # 4) 수동 갱신 --cache: 유효한 캐시만으로 다시 저장 (호출 0번)
    before = count("libSrch")
    with db.connect() as conn:
        conn.execute("DELETE FROM libraries")
    library_store.sync(cache_only=True)
    assert count("libSrch") == before
    print("캐시로 다시 저장 OK (호출 0번)")

    # 5) 끝까지 받지 못하면 DB를 바꾸지 않고 이전 목록을 씀 (같은 달 캐시가 있어도 갱신은 새로 받음)
    expire()
    global always_empty
    always_empty = True
    before = count("libSrch")
    assert len(library_store.all_libraries()) == 152
    used = count("libSrch") - before
    print(f"갱신 실패 시 이전 목록 유지 OK (호출 {used}번)")
    for f in (TEST_CACHE / "libSrch").glob("*.json"):
        f.unlink()
    expire()
    before = count("libSrch")
    assert len(library_store.all_libraries()) == 152
    used = count("libSrch") - before
    assert used == 3 + 3, used  # 100건 3번 + 10건 첫 페이지 3번에서 멈춤
    always_empty = False
    print(f"캐시도 없을 때 호출이 늘어나지 않음 OK (호출 {used}번)")


def check_cache_ttl() -> None:
    # 같은 날 다시 부르면 캐시
    library_api.book_exists("111", "9780000000001")
    library_api.book_exists("111", "9780000000001")
    assert count("bookExist") == 1
    # 캐시가 어제 것이면 다시 호출
    path = library_api._cache_path("bookExist", {"libCode": "111", "isbn13": "9780000000001"})
    record = json.loads(path.read_text(encoding="utf-8"))
    record["fetched_at"] = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    library_api.book_exists("111", "9780000000001")
    assert count("bookExist") == 2
    # 도서 상세는 30일 안이면 캐시
    library_api.book_detail("9780000000002")
    path = library_api._cache_path("srchDtlList", {"isbn13": "9780000000002", "loaninfoYN": "N"})
    if not path.exists():  # 파라미터 이름이 달라도 검사가 깨지지 않게 실제 파일을 찾는다
        path = next((TEST_CACHE / "srchDtlList").glob("*.json"))
    record = json.loads(path.read_text(encoding="utf-8"))
    record["fetched_at"] = (datetime.now() - timedelta(days=10)).isoformat(timespec="seconds")
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    library_api.book_detail("9780000000002")
    assert count("srchDtlList") == 1
    # live 모드와 force는 캐시가 있어도 호출
    with mock.patch.object(library_api, "MODE", "live"):
        library_api.book_detail("9780000000002")
    assert count("srchDtlList") == 2
    library_api.call("bookExist", force=True, libCode="111", isbn13="9780000000001")
    assert count("bookExist") == 3
    print("API별 캐시 유효 기간 OK (대출 여부는 당일, 도서 상세는 30일, live·force는 항상 호출)")


def check_new_arrivals() -> None:
    # since까지만 받음: 12/14 이후 15건 → 2쪽째에서 12/13이 보여 멈춤
    books = library_api.new_arrivals("111435", since="2026-12-14")
    assert len(books) == 15 and all(b["reg_date"] >= "2026-12-14" for b in books), books
    assert count("newArrivalBook") == 2, count("newArrivalBook")
    # since가 없으면 max_pages쪽까지만 (기본 3쪽 = 30건)
    assert len(library_api.new_arrivals("111435")) == 30
    assert count("newArrivalBook") == 3  # 1·2쪽은 같은 날 캐시
    # 전체 건수에 닿으면 멈춤
    assert len(library_api.new_arrivals("111435", max_pages=10)) == 45
    assert count("newArrivalBook") == 5
    # 신착 정보를 주지 않는 도서관
    try:
        library_api.new_arrivals("111020")
        raise AssertionError("libCodeErr가 오류로 나와야 함")
    except library_api.LibraryAPIError as e:
        assert "libCodeErr" in str(e)
    print("신착 페이지 넘기기 OK (10건씩, since·최대 쪽수·전체 건수에서 멈춤, 미제공 도서관은 오류)")


def check_arrival_support() -> None:
    """U-2: 등록한 도서관이 신착을 주는지 한 번만 확인하고 DB에 남긴다. 세 경우(있음·없음·조회 실패)와 캐시."""
    support = library_store.check_arrival_support
    # 신착 있음: 첫 쪽 1번, new_arrivals 첫 쪽과 같은 요청(당일 캐시를 같이 씀)
    before = count("newArrivalBook")
    assert support("111600") is True
    assert count("newArrivalBook") == before + 1
    assert calls[-1][1] == {"libCode": "111600", "pageNo": 1, "pageSize": 10, "format": "json"}, calls[-1]
    # 신착 없음: libCodeErr·libTypeErr → False
    assert support("111020") is False and support("111314") is False
    assert count("newArrivalBook") == before + 3
    # 조회 실패: 확인 못 함(None), 저장하지 않음
    assert support("119999") is None
    assert count("newArrivalBook") == before + 4
    assert library_store.arrival_support(["111600", "111020", "111314", "119999"]) == \
        {"111600": True, "111020": False, "111314": False}, "조회 실패는 저장하지 않음"
    with db.connect() as conn:
        basis = {r["lib_code"]: r["basis"] for r in conn.execute("SELECT lib_code, basis FROM library_arrival_support")}
    assert basis == {"111600": "response", "111020": "libCodeErr", "111314": "libTypeErr"}, basis
    # 저장된 결과가 있으면 다시 부르지 않음 (다른 날·목록 갱신 뒤에도)
    assert support("111600") is True and support("111020") is False and support("111314") is False
    assert count("newArrivalBook") == before + 4
    # 도서관 목록을 지우고 다시 넣어도(sync·copy_from) 확인 결과는 남음 (따로 된 표). 이 검사가 마지막이라 지워도 됨
    with db.connect() as conn:
        conn.execute("DELETE FROM libraries")
    assert library_store.arrival_support(["111020"]) == {"111020": False}
    # 조회 실패한 도서관은 다음에 다시 확인 (그때도 실패면 None)
    assert support("119999") is None and count("newArrivalBook") == before + 5
    # 저장된 신착 응답이 있으면 호출 없이 '있음' (감지기가 받은 다른 달·다른 쪽 응답도)
    library_api._write_cache("newArrivalBook", {"libCode": "111700", "searchDt": "2026-11", "pageNo": 2,
                                                "pageSize": 10}, {"numFound": 0, "docs": []})
    assert support("111700") is True and count("newArrivalBook") == before + 5
    assert basis_of("111700") == "cache"
    # 캐시 모드·키 없음: 호출 없이 확인 못 함, 저장하지 않음
    with mock.patch.object(library_api, "MODE", "cache"):
        assert support("111800") is None
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""):
        assert support("111800") is None
    assert count("newArrivalBook") == before + 5 and library_store.arrival_support(["111800"]) == {}
    # 캐시 모드여도 이미 저장된 결과는 씀
    with mock.patch.object(library_api, "MODE", "cache"):
        assert support("111020") is False
    print("신착 제공 확인 OK (있음 True·없음 libCodeErr/libTypeErr False·조회 실패 None, 한 곳에 1번만, "
          "저장 뒤·목록 갱신 뒤 호출 0번, 저장된 응답이면 호출 0번, 캐시 모드·키 없음은 확인 못 함)")


def basis_of(code: str) -> str | None:
    with db.connect() as conn:
        row = conn.execute("SELECT basis FROM library_arrival_support WHERE lib_code = %s", (code,)).fetchone()
    return row and row["basis"]


def main() -> None:
    db.migrate()
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", "TEST"), \
         mock.patch.object(library_api, "CACHE_DIR", TEST_CACHE), \
         mock.patch.object(library_api, "EXAMPLE_CACHE_DIR", TEST_CACHE / "_example"), \
         mock.patch.object(library_api, "MODE", "auto"), \
         mock.patch.object(library_api, "RETRY_WAITS", (0, 0)), \
         mock.patch.object(requests, "get", fake_get):
        check_library_store()
        check_cache_ttl()
        check_new_arrivals()
        check_arrival_support()
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
