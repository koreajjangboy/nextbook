"""도서관 목록 DB 저장(월 1회 갱신)과 API별 캐시 유효 기간을 검사한다.

U-4: 읽기(화면·도구)는 갱신하지 않고 빈 목록이면 안내, 밤 갱신 --if-stale(30일 안 호출 0번·지나면 갱신·로그 한 줄),
갱신 중 다른 연결은 이전 목록을 봄(한 트랜잭션).
정보나루 HTTP 응답은 가짜로 대체하고, 임시 DB 스키마와 임시 캐시·로그 폴더만 쓴다 (실제 호출 0건).
실행: uv run python scripts/check_library_store.py
"""

import contextlib
import json
import os
import re
import runpy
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

from nextbook import config, db, library_api, library_store  # noqa: E402

TEST_CACHE = Path(tempfile.mkdtemp(prefix="nextbook_cache_"))
SYNC_LOG = TEST_CACHE / "logs" / "library_sync.log"  # 진짜 logs/library_sync.log에 쓰지 않음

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


def run_if_stale() -> tuple[int, str]:
    """README·스케줄러와 같은 명령(python -m nextbook.library_store --if-stale)을 실행한다.
    (종료 코드, 이번에 로그 파일에 더해진 줄)을 돌려준다. 로그는 한 번에 꼭 한 줄."""
    before = SYNC_LOG.read_text(encoding="utf-8").splitlines() if SYNC_LOG.exists() else []
    code = 0
    with mock.patch.object(sys, "argv", ["nextbook.library_store", "--if-stale"]):
        try:
            runpy.run_module("nextbook.library_store", run_name="__main__", alter_sys=False)
        except SystemExit as e:
            code = e.code or 0
    after = SYNC_LOG.read_text(encoding="utf-8").splitlines()
    assert len(after) == len(before) + 1, ("로그는 실행마다 한 줄", after[len(before):])
    line = after[-1]
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} KST  (갱신|건너뜀|실패): ", line), line
    return code, line


def readers_say_empty() -> None:
    """목록이 비었으면 읽는 함수 모두 갱신하지 않고 안내(LibraryListEmpty)를 냄."""
    before = count("libSrch")
    for fn, args in [(library_store.all_libraries, ()), (library_store.library_regions, ()),
                     (library_store.find_libraries_by_name, ("서울",)),
                     (library_store.library_homepages, (["110000"],))]:
        try:
            fn(*args)
            raise AssertionError(f"{fn.__name__}: 빈 목록이면 안내가 나와야 함")
        except library_store.LibraryListEmpty as e:
            assert str(e) == library_store.EMPTY_MESSAGE
            assert isinstance(e, library_api.LibraryAPIError), "따로 잡지 않는 곳은 '조회 실패'처럼 넘어감"
    assert count("libSrch") == before, "빈 목록이어도 화면·도구에서 갱신하지 않음"


def check_library_store() -> None:
    # 1) 목록이 비어 있으면 읽는 함수는 갱신하지 않고 안내 (호출 0번)
    readers_say_empty()
    assert library_store.EMPTY_MESSAGE == "도서관 목록이 없습니다. uv run python -m nextbook.library_store를 실행하세요"
    print("빈 목록이면 안내 OK (목록·지역·이름 검색·홈페이지 모두 LibraryListEmpty, 호출 0번)")

    # 2) 밤 갱신 --if-stale: 비어 있으면 만든다 (전국 목록 100건씩 2번)
    code, line = run_if_stale()
    assert code == 0 and "갱신: 목록 없음 → 153곳 저장 (정보나루 호출)" in line, line
    assert count("libSrch") == 2, calls
    regions = library_store.library_regions()
    assert regions["110000"] == 11 and regions["310001"] == 31
    assert regions["240001"] == 24 and regions["360001"] == 36, "전남광주통합특별시 구분"
    assert regions["310003"] == 31, "주소가 없으면 코드 앞자리가 같은 도서관의 지역"
    assert "990001" not in regions, "지역을 모르면 비워 둠"
    print(f"--if-stale 빈 목록 → 저장 OK (153곳, 호출 2번, 주소로 지역 결정, 로그: {line})")

    # 3) 그다음부터 읽기는 API를 부르지 않음
    assert len(library_store.all_libraries()) == 153
    found = library_store.find_libraries_by_name("경기 중앙")
    assert [x["lib_code"] for x in found] == ["310001"] and found[0]["region"] == "경기", found
    assert library_store.find_libraries_by_name("경기도서관") == []
    assert len(library_store.find_libraries_by_name("서울도서관1", limit=5)) == 5  # 띄어쓰기 무시
    assert library_store.find_libraries_by_name("  ") == []
    assert count("libSrch") == 2
    print("DB에서 조회 OK (목록·지역·이름 검색, 추가 호출 0번)")

    # 4) 30일 안이면 --if-stale은 아무것도 하지 않음 (호출 0번, '건너뜀' 한 줄)
    before = count("libSrch")
    code, line = run_if_stale()
    assert code == 0 and "건너뜀: 마지막 갱신" in line and "(0일 전, 30일 안)" in line, line
    with db.connect() as conn:  # 29일 지난 목록도 건너뜀
        conn.execute("UPDATE libraries SET synced_at = now() - interval '29 days'")
    code, line = run_if_stale()
    assert code == 0 and "(29일 전, 30일 안)" in line, line
    assert count("libSrch") == before
    print(f"--if-stale 30일 안 → 호출 0번 OK (로그: {line})")

    # 5) 30일이 지나도 화면·도구(읽기)는 갱신하지 않고 있는 목록을 씀 (U-4)
    for f in (TEST_CACHE / "libSrch").glob("*.json"):
        f.unlink()  # 지난 캐시가 있으면 그 페이지는 캐시로 대신 답하므로, 캐시가 없는 상황으로 확인
    expire()
    del LIBS[148]  # 310002가 목록에서 빠짐 → 갱신 때 지워져야 함
    before = count("libSrch")
    assert len(library_store.all_libraries()) == 153
    assert "310002" in library_store.library_regions()
    assert library_store.find_libraries_by_name("경기 작은")
    library_store.library_homepages(["310001"])
    assert count("libSrch") == before, "읽기 중에는 30일이 지나도 갱신하지 않음"
    print("30일 지나도 읽기는 갱신 안 함 OK (호출 0번, 이전 목록 그대로)")

    # 6) 30일이 지나면 --if-stale이 갱신. 빈 응답 페이지는 10건 단위로 나눠 받음
    empty_pages[(2, 100)] = 3  # 2페이지(100건)는 3번 모두 빈 응답 → 10건씩
    code, line = run_if_stale()
    used = count("libSrch") - before
    assert code == 0 and "→ 152곳 저장 (정보나루 호출)" in line, line
    assert used == 1 + 3 + 6, used  # 1페이지 1번 + 2페이지 3번 시도 + 10건 페이지 6개(101~152)
    assert len(library_store.all_libraries()) == 152
    assert "310002" not in library_store.library_regions()
    print(f"--if-stale 30일 지남 → 갱신 OK (빠진 도서관 삭제, 빈 페이지는 10건씩, 호출 {used}번, 로그: {line})")

    # 7) 키가 없거나 캐시 모드면 --if-stale도 호출 없이 저장된 응답으로 (심사자 재현)
    expire()
    before = count("libSrch")
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""):
        code, line = run_if_stale()
    assert code == 0 and "→ 152곳 저장 (저장된 응답으로)" in line, line
    assert count("libSrch") == before
    print(f"--if-stale 키 없음 → 저장된 응답으로 OK (호출 0번, 로그: {line})")

    # 8) 수동 갱신 --cache: 유효한 캐시만으로 다시 저장 (호출 0번)
    before = count("libSrch")
    with db.connect() as conn:
        conn.execute("DELETE FROM libraries")
    library_store.sync(cache_only=True)
    assert count("libSrch") == before
    print("캐시로 다시 저장 OK (호출 0번)")

    # 9) 갱신 도중 앱이 읽어도 비거나 반쯤 바뀐 목록이 보이지 않음 (sync는 트랜잭션 하나)
    check_sync_atomic()

    # 10) 호출이 모두 빈 응답이어도 같은 달 캐시가 있으면 갱신은 새로 부르고(force), 실패한 페이지는 캐시로 대신 답함
    expire()
    global always_empty
    always_empty = True
    before = count("libSrch")
    code, line = run_if_stale()
    used = count("libSrch") - before
    assert used > 0, "갱신은 캐시가 있어도 새로 부름"
    assert code == 0 and "→ 152곳 저장" in line and len(library_store.all_libraries()) == 152, (code, line)
    print(f"--if-stale 호출 실패 + 캐시 있음 → 캐시로 대신 OK (호출 {used}번, 로그: {line})")

    # 11) 캐시도 없어 끝까지 받지 못하면 DB를 바꾸지 않고 이전 목록 유지, 종료 코드 1, '실패' 한 줄
    for f in (TEST_CACHE / "libSrch").glob("*.json"):
        f.unlink()
    expire()
    before = count("libSrch")
    code, line = run_if_stale()
    used = count("libSrch") - before
    assert code == 1 and "실패: 마지막 갱신" in line and "이전 목록 유지" in line, (code, line)
    assert len(library_store.all_libraries()) == 152
    assert used == 3 + 3, used  # 100건 3번 + 10건 첫 페이지 3번에서 멈춤 (호출이 늘어나지 않음)
    always_empty = False
    print(f"--if-stale 실패 시 이전 목록 유지 OK (종료 코드 1, 호출 {used}번, 로그: {line})")

    # 12) DB에 연결하지 못해도 조용히 끝나지 않고 '실패' 한 줄, 종료 코드 1
    with mock.patch.object(db, "connect", side_effect=db.DatabaseNotConfigured("DATABASE_URL 없음")):
        code, line = run_if_stale()
    assert code == 1 and "실패: DB 준비 못 함 (DatabaseNotConfigured" in line, (code, line)
    with mock.patch.object(library_store, "last_synced", side_effect=RuntimeError("연결 끊김")):
        assert library_store.sync_if_stale() is False
    assert SYNC_LOG.read_text(encoding="utf-8").splitlines()[-1].endswith("실패: 도서관 목록을 읽지 못함 (RuntimeError: 연결 끊김)")
    print(f"--if-stale DB 실패도 로그 한 줄 OK (종료 코드 1, 로그: {line})")


def check_sync_atomic() -> None:
    """sync가 upsert와 삭제를 마친 뒤 커밋하기 직전에, 다른 연결(앱)로 읽어 본다.
    이름이 바뀐 도서관·빠진 도서관이 아직 이전 그대로여야 하고, 커밋 뒤에는 새 목록이어야 한다."""
    real_connect = db.connect
    seen: dict = {}

    def app_view() -> tuple[int, str, bool]:
        with real_connect() as conn:  # 앱의 연결과 같음 (따로 된 트랜잭션)
            n = conn.execute("SELECT count(*) AS n FROM libraries").fetchone()["n"]
            name = conn.execute("SELECT lib_name FROM libraries WHERE lib_code = '310001'").fetchone()["lib_name"]
            gone = conn.execute("SELECT 1 FROM libraries WHERE lib_code = '110000'").fetchone() is None
        return n, name, gone

    class Peek:
        def __init__(self, conn): self.conn = conn
        def __getattr__(self, name): return getattr(self.conn, name)
        def execute(self, sql, *args, **kw):
            result = self.conn.execute(sql, *args, **kw)
            if sql.startswith("DELETE FROM libraries WHERE NOT"):  # sync의 마지막 쓰기, 이 뒤에 커밋
                seen["during"] = app_view()
            return result

    @contextlib.contextmanager
    def peeking_connect():
        with real_connect() as conn:
            yield Peek(conn)

    old = app_view()
    assert old == (152, "경기 중앙도서관", False), old
    saved = list(LIBS)
    LIBS[147] = ("310001", "경기 새 중앙도서관", *LIBS[147][2:])  # 이름 바뀜
    del LIBS[0]  # 110000 빠짐
    try:
        with mock.patch.object(library_store.db, "connect", peeking_connect):
            assert library_store.sync() == 151
    finally:
        LIBS[:] = saved
    assert seen["during"] == old, f"커밋 전에 앱이 바뀐 목록을 봄: {seen['during']}"
    assert app_view() == (151, "경기 새 중앙도서관", True), app_view()
    library_store.sync(cache_only=False)  # 원래 목록으로 되돌림
    assert app_view() == old
    print(f"갱신 중 읽기 OK (커밋 전 다른 연결은 이전 목록 {old[0]}곳·이전 이름, 커밋 뒤 새 목록 — 한 트랜잭션)")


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
         mock.patch.object(library_store, "SYNC_LOG", SYNC_LOG), \
         mock.patch.object(config, "LOG_DIR", SYNC_LOG.parent), \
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
