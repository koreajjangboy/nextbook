"""Step 2-1 완료 확인: 에이전트 읽기 도구 6종이 모두 동작하고 에이전트에 연결되는지 검사한다.

임시 DB 스키마에서만 쓰고 끝나면 지운다. 정보나루 HTTP 응답은 가짜로 대체한다. LLM은 부르지 않는다.
실행: uv run python scripts/check_tools.py
"""

import json
import os
import sys
import tempfile
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

import requests  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

TEST_CACHE = Path(tempfile.mkdtemp(prefix="nextbook_cache_"))  # 가짜 응답은 진짜 캐시(data/cache)에 쓰지 않음

from nextbook import db, history_store as hs, library_api, library_store, profile_store as ps, tools  # noqa: E402
from nextbook.db import DatabaseNotConfigured  # noqa: E402

ISBN = "9780000000060"


class Resp:
    def __init__(self, body): self.body = body
    def raise_for_status(self): pass
    def json(self): return {"response": self.body}
    @property
    def text(self): return json.dumps(self.json(), ensure_ascii=False)


def fake_get(url, params, timeout):
    endpoint = url.rsplit("/", 1)[-1]
    if endpoint == "bookExist":
        return Resp({"result": {"hasBook": "Y", "loanAvailable": "N"}})
    if endpoint == "srchDtlList":
        return Resp({"detail": [{"book": {"bookname": "테스트 책", "isbn13": ISBN, "class_no": "005",
                                          "description": "소개", "bookImageURL": "http://img"}}]})
    if endpoint == "newArrivalBook":
        return Resp({"docs": [{"doc": {"bookname": "신착 책", "isbn13": ISBN, "bookImageURL": "x"}}]})
    if endpoint in ("libSrch", "libSrchByBook"):
        return Resp({"numFound": 1, "libs": [{"lib": {"libCode": "111", "libName": "테스트도서관",
                                                       "address": "서울특별시 강남구", "latitude": "37.5", "longitude": "127.03"}}]})
    raise AssertionError(f"예상하지 못한 호출: {endpoint}")


def call(tool, **kwargs):
    return tool.invoke(kwargs)


def main() -> None:
    db.migrate()
    profile = ps.load_profile("sample")
    ps.save_profile({**profile, "read_books": [{"isbn13": ISBN, "title": "테스트 책"}],
                     "home_point": {"lat": 37.5, "lon": 127.03, "label": "테스트"}})
    # 예전에 저장된 프로필처럼 지금은 쓰지 않는 필드를 DB에 직접 남겨 둔다 (도구 결과에는 빠져야 함)
    old = {key: {"topic": "예전 값"} for key in ps.DROPPED_KEYS}
    with db.connect() as conn:
        conn.execute("UPDATE profiles SET data = data || %s WHERE user_id = 'sample'", (Jsonb(old),))
    tool_profile = json.loads(call(tools.get_user_profile))
    assert not set(ps.DROPPED_KEYS) & set(tool_profile), tool_profile.keys()
    with mock.patch.object(ps, "connect", side_effect=DatabaseNotConfigured("DB 없음")):
        assert set(json.loads(call(tools.get_user_profile))) == set(ps.read_seed("sample")), "DB 없을 때는 초기 데이터 파일"
    print(f"get_user_profile OK (예전 필드 {list(ps.DROPPED_KEYS)}는 DB에 있어도 결과에서 빠짐)")

    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", "TEST"), \
         mock.patch.object(requests, "get", fake_get), \
         mock.patch.object(library_api, "CACHE_DIR", TEST_CACHE), \
         mock.patch.object(library_api, "EXAMPLE_CACHE_DIR", TEST_CACHE / "_example"):
        assert json.loads(call(tools.get_user_profile))["user_id"] == "sample"
        assert json.loads(call(tools.check_book_availability, lib_code="111", isbn13=ISBN))["loan_available"] is False
        detail = json.loads(call(tools.get_book_detail, isbn13=ISBN))
        assert detail["class_no"] == "005" and "bookImageURL" not in detail  # 표지 URL은 AI 입력 금지
        arrivals = json.loads(call(tools.get_new_arrivals, lib_code="111"))
        assert arrivals[0]["isbn13"] == ISBN and "bookImageURL" not in arrivals[0]
        # 도서관 목록이 비었으면 갱신하지 않고 만드는 명령을 안내 (U-4)
        assert call(tools.find_nearby_available, isbn13=ISBN) == library_store.EMPTY_MESSAGE
        library_store.sync()  # 밤 갱신 명령처럼 먼저 만든다 (가짜 목록)
        assert json.loads(call(tools.find_nearby_available, isbn13=ISBN))["holding"][0]["lib_code"] == "111"
    print("정보나루 도구 5종 OK (표지 URL 제외 확인)")

    empty = json.loads(call(tools.get_history, isbn13=ISBN))
    assert empty["notification_count"] == 0 and empty["dismissed"] is False and empty["rejected_actions"] == []
    assert empty["in_read_books"] is True and empty["in_wishlist"] is False

    d = hs.record_decision("sample", "new_arrival", "act", "관심 주제와 일치", isbn13=ISBN, event_id="e1")
    hs.record_decision("sample", "new_arrival", "silent", "이미 알림", isbn13=ISBN, event_id="e2")
    a = hs.request_approval("sample", "reservation_guide", isbn13=ISBN, decision_id=d)
    hs.decide_approval(a, approved=False, note="바쁨")

    book = json.loads(call(tools.get_history, isbn13=ISBN))
    assert book["notification_count"] == 1 and book["rejected_actions"] == ["reservation_guide"]
    assert book["dismissed"] is False, "이 행동만 거절했으니 책은 관심 없음이 아님"
    assert [x["decision"] for x in book["decisions"]] == ["silent", "act"]
    assert book["approvals"][0]["status"] == "rejected"

    summary = json.loads(call(tools.get_history))
    assert summary["last_7_days"]["act"] == 1 and summary["last_7_days"]["silent"] == 1
    assert summary["last_7_days"]["hold"] == 0 and len(summary["recent_decisions"]) == 2
    print("get_history OK (책별 알림 횟수·거절·목록 여부, 최근 7일 요약)")

    from nextbook.agent import build_agent
    from nextbook.tools import READ_TOOLS
    names = [t.name for t in READ_TOOLS]
    assert names == ["get_user_profile", "check_book_availability", "get_book_detail",
                     "get_new_arrivals", "find_nearby_available", "get_history"], names
    build_agent()  # 모델 객체만 만들고 호출은 하지 않는다
    print("에이전트 연결 OK (읽기 도구 6종)")


if __name__ == "__main__":
    try:
        main()
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
