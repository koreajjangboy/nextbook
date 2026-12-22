"""Step 1-5 완료 확인: 이벤트 형식, 재생기, 실시간 감지기를 검사한다.

임시 DB 스키마에서만 쓰고 끝나면 지운다. 정보나루 응답은 가짜로 대체한다 (키 없이 실행 가능).
실행: uv run python scripts/check_events.py
"""

import json
import os
import sys
import tempfile
import uuid
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

from nextbook import db, detectors, library_api, profile_store as ps, replay  # noqa: E402
from nextbook.events import EventError, validate  # noqa: E402

BOOK = {"isbn13": "9780000000010", "bookname": "테스트 책"}


def ev(event_id, event_type, occurred_at, payload, user_id="sample", source="replay"):
    return {"event_id": event_id, "user_id": user_id, "type": event_type,
            "occurred_at": occurred_at, "source": source, "payload": payload}


def check_validation() -> None:
    good = ev("e1", "new_arrival", "2026-12-16T09:00:00+09:00", {"lib_code": "111", "book": BOOK})
    assert validate(good).isbn13 == BOOK["isbn13"]
    bad_cases = [
        ({**good, "type": "weather"}, "알 수 없는 type"),
        ({**good, "occurred_at": "2026-12-16T09:00:00"}, "시간대"),
        ({**good, "payload": {"book": BOOK}}, "lib_code"),
        ({**good, "payload": {"lib_code": "111", "book": {"isbn13": "1"}}}, "bookname"),
        ({**good, "source": "manual"}, "source"),
    ]
    for case, expected in bad_cases:
        try:
            validate(case)
            raise AssertionError(f"통과하면 안 됨: {expected}")
        except EventError as e:
            assert expected in str(e), (expected, e)
    print("이벤트 형식 검증 OK")


def check_replay() -> None:
    scenario = [  # 일부러 시간 순서를 섞고, 형식 오류 1건을 넣는다
        ev("s2", "due_soon", "2026-12-16T10:00:00+09:00",
           {"lib_code": "111", "book": BOOK, "due_date": "2026-12-19", "days_left": 3}),
        ev("s1", "new_arrival", "2026-12-16T09:00:00+09:00", {"lib_code": "111", "book": BOOK}),
        ev("s3", "popularity_change", "2026-12-16T00:30:00Z",  # 09:30 KST, 시간대가 달라도 정렬
           {"book": BOOK, "rank": 3, "previous_rank": 12, "basis": "30대"}),
        ev("bad", "finished_reading", "2026-12-16T11:00:00+09:00", {"book": BOOK}),
        ev("nouser", "new_arrival", "2026-12-16T11:00:00+09:00", {"lib_code": "111", "book": BOOK},
           user_id="nobody"),
    ]
    path = Path(tempfile.mkdtemp()) / "scenario.json"
    path.write_text(json.dumps({"events": scenario}, ensure_ascii=False), encoding="utf-8")

    seen = []
    report = replay.replay(path, handler=lambda e: seen.append(e.event_id))
    assert seen == ["s1", "s3", "s2"], seen
    rejected = dict(report.rejected)
    assert "finished_on" in rejected["bad"] and "프로필 없음" in rejected["nouser"], rejected

    seen.clear()
    report = replay.replay(path, handler=lambda e: seen.append(e.event_id))
    assert seen == [] and sorted(report.skipped) == ["s1", "s2", "s3"]

    seen.clear()
    replay.replay(path, handler=lambda e: seen.append(e.event_id), reset=True)
    assert seen == ["s1", "s3", "s2"]

    def failing(e):
        raise RuntimeError("처리 실패")
    other = Path(path.parent) / "fail.json"
    other.write_text(json.dumps([ev("f1", "new_arrival", "2026-12-16T09:00:00+09:00",
                                    {"lib_code": "111", "book": BOOK})]), encoding="utf-8")
    try:
        replay.replay(other, handler=failing)
    except RuntimeError:
        pass
    seen.clear()
    replay.replay(other, handler=lambda e: seen.append(e.event_id))
    assert seen == ["f1"], "실패한 이벤트는 다음 실행에서 다시 처리돼야 함"
    print("재생기 OK (시간 정렬, 형식 오류 거부, 중복 건너뜀, --reset, 실패 후 재처리)")


def check_detectors() -> None:
    profile = ps.load_profile("sample")
    profile["libraries"] = [{"lib_code": "111", "lib_name": "테스트도서관", "priority": 1}]
    profile["wishlist"] = [{"isbn13": "9780000000020", "title": "찜한 책"}]
    profile["loans"] = [
        {"isbn13": "9780000000030", "title": "D-3 책", "lib_code": "111", "due_date": "2026-12-19"},
        {"isbn13": "9780000000031", "title": "D-1 책", "lib_code": "111", "due_date": "2026-12-17"},
        {"isbn13": "9780000000032", "title": "여유 있는 책", "lib_code": "111", "due_date": "2026-12-30"},
        {"isbn13": "9780000000033", "title": "연체된 책", "lib_code": "111", "due_date": "2026-12-10"},
    ]
    ps.save_profile(profile)
    today = date(2026, 12, 16)

    arrivals = [{"isbn13": "9780000000040", "bookname": "신착 책", "class_no": "004"}]
    loan_state = {"available": False}
    # 신착은 detect_all에 들어가지 않는다 (따로 처리, 기본 꺼짐: scripts/check_live_arrivals.py)
    with mock.patch.object(library_api, "new_arrivals", side_effect=AssertionError("신착 API 호출")), \
         mock.patch.object(library_api, "book_exists", side_effect=lambda lib, isbn: {
             "lib_code": lib, "isbn13": isbn, "has_book": True,
             "loan_available": loan_state["available"], "basis": "조회일 전날의 대출 상태"}):
        events = detectors.detect_all("sample", today)
        types = sorted(e["type"] for e in events)
        assert types == ["due_soon", "due_soon"], types  # 찜한 책은 아직 대출 불가
        stages = sorted(e["payload"]["stage"] for e in events if e["type"] == "due_soon")
        assert stages == ["D-1", "D-3"], stages
        for e in events:
            validate(e)  # 감지기 이벤트도 같은 형식
        assert all(e["source"] == "live" for e in events)

        report = replay.process(events, handler=lambda e: None)
        assert len(report.handled) == 2
        assert len(replay.process(detectors.detect_all("sample", today), lambda e: None).handled) == 0

        loan_state["available"] = True  # 찜한 책이 대출 가능해짐
        events = detectors.detect_all("sample", today)
        new = [e for e in events if e["type"] == "wishlist_available"]
        assert len(new) == 1 and new[0]["payload"]["previous_loan_available"] is False
        report = replay.process(events, handler=lambda e: None)
        assert report.handled == [new[0]["event_id"]], report
        assert [x["lib_code"] for x in new[0]["payload"]["available_libraries"]] == ["111"]

        # 찜한 책이 여러 도서관에서 빌릴 수 있게 되면 이벤트는 하나, 도서관은 우선순위대로 모두
        saved = ps.load_profile("sample")
        two = [{"lib_code": "333", "lib_name": "둘째", "priority": 2}, {"lib_code": "222", "lib_name": "첫째", "priority": 1}]
        ps.save_profile({**saved, "libraries": two})
        new = [e for e in detectors.detect_all("sample", today) if e["type"] == "wishlist_available"]
        assert len(new) == 1 and new[0]["payload"]["lib_code"] == "222", new
        assert [x["lib_code"] for x in new[0]["payload"]["available_libraries"]] == ["222", "333"], new
        validate(new[0])
        assert not [e for e in detectors.detect_all("sample", today) if e["type"] == "wishlist_available"]

        # 도중에 조회가 실패하면 상태를 저장하지 않아, 다음 실행에서 다시 감지한다
        ps.save_profile({**saved, "libraries": [{"lib_code": "444", "priority": 1}, {"lib_code": "555", "priority": 2}]})
        good = library_api.book_exists.side_effect
        def flaky(lib, isbn):
            if lib == "555":
                raise library_api.LibraryAPIError("일시 오류")
            return good(lib, isbn)
        with mock.patch.object(library_api, "book_exists", side_effect=flaky):
            assert not [e for e in detectors.detect_all("sample", today) if e["type"] == "wishlist_available"]
        new = [e for e in detectors.detect_all("sample", today) if e["type"] == "wishlist_available"]
        assert len(new) == 1 and len(new[0]["payload"]["available_libraries"]) == 2, new
        ps.save_profile(saved)

    with mock.patch.object(library_api, "new_arrivals",
                           side_effect=library_api.LibraryAPIError("키 미활성")), \
         mock.patch.object(library_api, "book_exists",
                           side_effect=library_api.LibraryAPIError("키 미활성")):
        events = detectors.detect_all("sample", today)
        assert sorted(e["type"] for e in events) == ["due_soon", "due_soon"]

    # 신착: 신착을 주지 않는 도서관이 있어도 다른 도서관은 계속 (첫 실행이라 기준선)
    profile = ps.load_profile("sample")
    ps.save_profile({**profile, "libraries": [{"lib_code": "bad", "lib_name": "미제공"},
                                              {"lib_code": "111", "lib_name": "테스트"}]})
    seen = []
    def fake_arrivals(lib_code, month=None, since=None, max_pages=None, stop_at=None):
        seen.append((lib_code, month))
        if lib_code == "bad":
            raise library_api.LibraryAPIError("libCodeErr")
        return arrivals
    with mock.patch.object(library_api, "new_arrivals", side_effect=fake_arrivals):
        summary = detectors.collect_new_arrivals(ps.load_profile("sample"), today)
    assert summary == {"baseline": 1, "queued": 0, "failed": ["bad"]}, summary
    assert seen == [("bad", "2026-12"), ("111", "2026-12"), ("111", "2026-11")], seen
    ps.save_profile(profile)
    print("실시간 감지기 OK (찜한 책 대출 가능: 여러 도서관은 한 이벤트, D-3/D-1, API 실패 시 나머지 계속, 신착은 따로)")


if __name__ == "__main__":
    try:
        db.migrate()
        check_validation()
        check_replay()
        check_detectors()
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
