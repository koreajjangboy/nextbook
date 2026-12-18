"""Step 4-3 신착 실시간 감지 사전 조건 확인.

기본 꺼짐, 기준선, 이미 본 책에서 멈추기, 월 경계(이번 달·지난달), 관심 필터, 하루 판단 상한과 이월,
실패 후 재시도를 검사한다. 정보나루는 가짜 응답(library_api.call 대체)으로, LLM 판단은 가짜 처리기로 대신한다.
임시 DB 스키마에서만 쓰고 끝나면 지운다.
실행: uv run python scripts/check_live_arrivals.py
"""

import os
import sys
import uuid
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA
for name in ("NEXTBOOK_LIVE_ARRIVALS", "NEXTBOOK_ARRIVAL_MAX_PAGES", "NEXTBOOK_DAILY_JUDGE_LIMIT"):
    os.environ.pop(name, None)

import requests  # noqa: E402

from nextbook import config, db, detectors, history_store as hs, library_api  # noqa: E402
from nextbook import prefilter, profile_store as ps  # noqa: E402
from nextbook.events import validate  # noqa: E402

USER = "sample"
LIB = "111"
DEC, NOV = "2026-12", "2026-11"
_seq = iter(range(1, 10000))

FEED: dict[tuple[str, str], list[dict]] = {}   # (도서관, 달) → 최신순 신착
CALLS: list[tuple[str, str, int]] = []         # (도서관, 달, 쪽)
FAIL_PAGES: set[tuple[str, str, int]] = set()  # 이 쪽을 부르면 실패


def book(class_no: str = "331", name: str | None = None) -> dict:
    n = next(_seq)
    return {"isbn13": f"9780000{n:06d}", "bookname": name or f"신착{n}", "class_no": class_no,
            "reg_date": "2026-12-01"}


def fake_call(endpoint: str, force: bool = False, **params):
    assert endpoint == "newArrivalBook", endpoint
    key = (params["libCode"], params["searchDt"], params["pageNo"])
    CALLS.append(key)
    if key in FAIL_PAGES:
        raise library_api.LibraryAPIError("가짜 실패")
    books = FEED.get(key[:2], [])
    start = (params["pageNo"] - 1) * params["pageSize"]
    return {"numFound": len(books), "docs": [{"doc": b} for b in books[start:start + params["pageSize"]]]}


def no_network(*args, **kwargs):
    raise AssertionError("실제 네트워크 호출 시도")


class FakeJudge:
    """LLM 판단 대신 받은 ISBN을 기록한다. fail_on에 든 ISBN은 실패시킨다."""

    def __init__(self):
        self.seen: list[str] = []
        self.fail_on: set[str] = set()

    def __call__(self, event):
        validate(event.to_dict())
        if event.isbn13 in self.fail_on:
            raise RuntimeError("가짜 판단 실패")
        self.seen.append(event.isbn13)


def statuses() -> dict[str, str]:
    with db.connect() as conn:
        rows = conn.execute("SELECT isbn13, status FROM seen_arrivals WHERE user_id = %s",
                            (USER,)).fetchall()
    return {r["isbn13"]: r["status"] for r in rows}


def set_profile(**changes) -> None:
    ps.save_profile({**ps.load_profile(USER), **changes})


def check_config() -> None:
    assert config.live_arrivals_enabled() is False
    assert config.arrival_max_pages() == 3 and config.daily_judge_limit() == 10
    with mock.patch.dict(os.environ, {"NEXTBOOK_LIVE_ARRIVALS": "1", "NEXTBOOK_ARRIVAL_MAX_PAGES": "5",
                                      "NEXTBOOK_DAILY_JUDGE_LIMIT": "0"}):
        assert config.live_arrivals_enabled() and config.arrival_max_pages() == 5
        assert config.daily_judge_limit() == 0
    for name, bad in (("NEXTBOOK_ARRIVAL_MAX_PAGES", "0"), ("NEXTBOOK_DAILY_JUDGE_LIMIT", "-1"),
                      ("NEXTBOOK_DAILY_JUDGE_LIMIT", "열")):
        with mock.patch.dict(os.environ, {name: bad}):
            try:
                (config.arrival_max_pages if "PAGES" in name else config.daily_judge_limit)()
                raise AssertionError(f"{name}={bad}는 오류여야 함")
            except ValueError:
                pass
    print("설정 OK (기본 꺼짐, 쪽수 3, 하루 10권, 환경 변수로 바꿈, 잘못된 값은 오류)")


def check_default_off() -> None:
    judge = FakeJudge()
    FEED[(LIB, DEC)] = [book() for _ in range(3)]
    assert detectors.run_new_arrivals(USER, judge, date(2026, 12, 17)) is None
    assert CALLS == [] and judge.seen == [] and statuses() == {}
    print("기본 꺼짐 OK (신착 API 호출 0번, 기록 없음)")


def check_baseline_stop_month() -> None:
    today = date(2026, 12, 17)
    FEED[(LIB, DEC)] = [book() for _ in range(15)]
    FEED[(LIB, NOV)] = [book() for _ in range(5)]
    judge = FakeJudge()
    CALLS.clear()
    result = detectors.run_new_arrivals(USER, judge, today)
    assert result["baseline"] == 20 and result["queued"] == 0, result
    assert judge.seen == [] and set(statuses().values()) == {"baseline"}
    assert sorted({(m, p) for _, m, p in CALLS}) == [(NOV, 1), (DEC, 1), (DEC, 2)], CALLS
    print("기준선 OK (처음 보는 도서관: 두 달 20권을 본 책으로만 기록, 판단 0번)")

    # 이번 달 맨 앞에 새 책 2권, 지난달에 늦게 반영된 새 책 1권 (월 경계)
    new_dec = [book(), book()]
    late_nov = book()
    FEED[(LIB, DEC)] = new_dec + FEED[(LIB, DEC)]
    FEED[(LIB, NOV)] = [late_nov] + FEED[(LIB, NOV)]
    CALLS.clear()
    result = detectors.run_new_arrivals(USER, judge, today)
    assert result["queued"] == 3 and result["judged"] == 3, result
    assert CALLS == [(LIB, DEC, 1), (LIB, NOV, 1)], f"이미 본 책에서 멈춰야 함: {CALLS}"
    assert sorted(judge.seen) == sorted(b["isbn13"] for b in [*new_dec, late_nov])
    assert all(statuses()[b["isbn13"]] == "done" for b in [*new_dec, late_nov])

    judge.seen.clear()
    CALLS.clear()
    result = detectors.run_new_arrivals(USER, judge, today)
    assert result["queued"] == 0 and judge.seen == [] and len(CALLS) == 2
    print("멈추기 OK (이미 본 책이 나오면 1쪽에서 멈춤, 다시 실행하면 새 책 0권)")

    # 쪽수 상한: 새 책이 상한(3쪽=30권)보다 많으면 3쪽까지만
    FEED[(LIB, DEC)] = [book() for _ in range(35)] + FEED[(LIB, DEC)]
    CALLS.clear()
    with mock.patch.dict(os.environ, {"NEXTBOOK_DAILY_JUDGE_LIMIT": "100"}):
        result = detectors.run_new_arrivals(USER, judge, today)
    assert result["queued"] == 30 and [c for c in CALLS if c[1] == DEC] == [
        (LIB, DEC, 1), (LIB, DEC, 2), (LIB, DEC, 3)], (result, CALLS)

    # 월이 바뀜: 1월에는 2027-01과 2026-12를 본다. 12월 목록은 이미 봤으므로 바로 멈춤
    CALLS.clear()
    FEED[(LIB, "2027-01")] = [book()]
    judge.seen.clear()
    result = detectors.run_new_arrivals(USER, judge, date(2027, 1, 2))
    assert detectors.arrival_months(date(2027, 1, 2)) == ["2027-01", DEC]
    assert CALLS == [(LIB, "2027-01", 1), (LIB, DEC, 1)] and result["queued"] == 1, (CALLS, result)
    print("월 경계 OK (이번 달·지난달 모두 확인, 지난달에 늦게 반영된 책도 감지, 1월엔 12월 확인, 쪽수 상한 3쪽)")


def check_new_library_baseline_all_or_nothing() -> None:
    today = date(2026, 12, 17)
    profile = ps.load_profile(USER)
    set_profile(libraries=[*profile["libraries"], {"lib_code": "222", "lib_name": "새 도서관"}])
    FEED[("222", DEC)] = [book() for _ in range(3)]
    FEED[("222", NOV)] = [book() for _ in range(3)]
    FAIL_PAGES.add(("222", NOV, 1))
    judge = FakeJudge()
    result = detectors.run_new_arrivals(USER, judge, today)
    assert result["failed"] == ["222"] and not hs.library_has_seen_arrivals(USER, "222"), result
    FAIL_PAGES.clear()
    result = detectors.run_new_arrivals(USER, judge, today)
    assert result["baseline"] == 6 and judge.seen == [], result
    set_profile(libraries=profile["libraries"])
    print("기준선 실패 OK (한 달이라도 못 받으면 기록하지 않고 다음 실행에서 다시 기준선)")


def check_filter() -> None:
    today = date(2026, 12, 16)  # 12/17은 위 검사에서 이미 상한을 넘게 판단함
    set_profile(interests={"kdc": ["0", "3"], "keywords": ["인공지능"]})
    novel = book("813")
    ai_novel = book("813", name="인공지능 소설")
    computer = book("004")
    social = book("331")
    no_class = book("")
    FEED[(LIB, DEC)] = [novel, ai_novel, computer, social, no_class] + FEED[(LIB, DEC)]
    judge = FakeJudge()
    result = detectors.run_new_arrivals(USER, judge, today)
    assert sorted(judge.seen) == sorted(b["isbn13"] for b in (ai_novel, computer, social)), judge.seen
    assert result["filtered"] == 2 and result["judged"] == 3, result
    assert statuses()[novel["isbn13"]] == "filtered" and statuses()[no_class["isbn13"]] == "filtered"

    # 예전 관심 세부 주제(interests.dtl_kdc, 12/18 뺌)가 남아 있어도 쓰지 않음
    assert not prefilter.matches_interests({"class_no": "004"}, {"kdc": ["3"], "dtl_kdc": ["00"], "keywords": []})
    # 관심 설정이 비어 있으면 거르지 않음
    assert prefilter.matches_interests({"class_no": "813"}, {"kdc": [], "keywords": []})
    assert prefilter.matches_interests({"class_no": "813"}, None)
    set_profile(interests={"kdc": [], "keywords": []})
    novel2 = book("813")
    FEED[(LIB, DEC)] = [novel2] + FEED[(LIB, DEC)]
    judge.seen.clear()
    detectors.run_new_arrivals(USER, judge, today)
    assert judge.seen == [novel2["isbn13"]], judge.seen

    # 재생 시나리오의 판단 경로(prefilter.check)는 관심 밖 책도 그대로 넘김
    set_profile(interests={"kdc": ["3"], "keywords": []})
    raw = {"event_id": "replay-novel", "user_id": USER, "type": "new_arrival",
           "occurred_at": "2026-12-17T09:00:00+09:00", "source": "replay",
           "payload": {"lib_code": LIB, "book": {"isbn13": "9780000999999", "bookname": "소설",
                                                  "class_no": "813"}}}
    assert prefilter.check(validate(raw), ps.load_profile(USER)) is None
    print("관심 필터 OK (KDC 대주제·키워드 중 하나라도 맞으면 판단, 아니면 LLM 0번, 비어 있으면 거르지 않음, 재생 경로 그대로)")


def check_limit_and_carry() -> None:
    set_profile(interests={"kdc": [], "keywords": []})
    day1, day2 = date(2026, 12, 18), date(2026, 12, 19)
    first = [book() for _ in range(5)]
    FEED[(LIB, DEC)] = first + FEED[(LIB, DEC)]
    judge = FakeJudge()
    with mock.patch.dict(os.environ, {"NEXTBOOK_DAILY_JUDGE_LIMIT": "2"}):
        result = detectors.run_new_arrivals(USER, judge, day1)
        assert result["judged"] == 2 and result["deferred"] == 3, result
        result = detectors.run_new_arrivals(USER, judge, day1)  # 같은 날 다시: 상한이 차 있음
        assert result["judged"] == 0 and result["deferred"] == 3 and len(judge.seen) == 2, result
        pending = {r["isbn13"] for r in hs.pending_arrivals(USER)}
        assert len(pending) == 3 and pending <= {b["isbn13"] for b in first}

        # 다음 날: 새 책이 들어와도 어제 넘친 책을 먼저 처리
        newer = book()
        FEED[(LIB, DEC)] = [newer] + FEED[(LIB, DEC)]
        judge.seen.clear()
        result = detectors.run_new_arrivals(USER, judge, day2)
        assert set(judge.seen) <= pending and len(judge.seen) == 2, judge.seen
        assert statuses()[newer["isbn13"]] == "pending" and result["deferred"] == 2, result
    assert hs.arrivals_judged_on(USER, day1) == 2 and hs.arrivals_judged_on(USER, day2) == 2
    detectors.run_new_arrivals(USER, judge, day2)  # 기본 상한 10권: 남은 책 처리
    assert hs.pending_arrivals(USER) == []
    print("하루 상한 OK (상한까지만 판단, 넘친 책은 대기로 저장, 다음 날 먼저 처리, 날짜는 KST)")


def check_failure_retry() -> None:
    today = date(2026, 12, 20)
    a, b, c = book(), book(), book()
    FEED[(LIB, DEC)] = [a, b, c] + FEED[(LIB, DEC)]
    judge = FakeJudge()
    judge.fail_on = {b["isbn13"]}
    result = detectors.run_new_arrivals(USER, judge, today)
    assert result["error"] and statuses()[b["isbn13"]] == "pending", result
    assert not hs.is_event_processed(USER, f"new_arrival:{LIB}:{b['isbn13']}")
    left = {r["isbn13"] for r in hs.pending_arrivals(USER)}
    assert b["isbn13"] in left and (left | set(judge.seen)) == {a["isbn13"], b["isbn13"], c["isbn13"]}

    judge.fail_on.clear()
    result = detectors.run_new_arrivals(USER, judge, today)
    assert result["error"] is None and hs.pending_arrivals(USER) == [], result
    assert sorted(judge.seen) == sorted([a["isbn13"], b["isbn13"], c["isbn13"]]), judge.seen

    # 처리 흐름은 끝났는데 'done' 표시 전에 멈춘 경우: 다음 실행에서 중복 판단 없이 done
    d = book()
    FEED[(LIB, DEC)] = [d] + FEED[(LIB, DEC)]
    with mock.patch.object(hs, "finish_arrival", side_effect=RuntimeError("중단")):
        try:
            detectors.run_new_arrivals(USER, judge, today)
            raise AssertionError("중단돼야 함")
        except RuntimeError:
            pass
    assert statuses()[d["isbn13"]] == "pending"
    judge.seen.clear()
    detectors.run_new_arrivals(USER, judge, today)
    assert judge.seen == [] and statuses()[d["isbn13"]] == "done"

    # 받는 도중 실패(2쪽): 그 달은 기록하지 않고, 다음 실행에서 처음부터 다시 받음
    many = [book() for _ in range(12)]
    FEED[(LIB, DEC)] = many + FEED[(LIB, DEC)]
    FAIL_PAGES.add((LIB, DEC, 2))
    result = detectors.run_new_arrivals(USER, judge, today)
    assert result["queued"] == 0 and result["failed"] == [LIB], result
    assert not any(x["isbn13"] in statuses() for x in many)
    FAIL_PAGES.clear()
    with mock.patch.dict(os.environ, {"NEXTBOOK_DAILY_JUDGE_LIMIT": "100"}):  # 이 날 이미 3권 판단함
        result = detectors.run_new_arrivals(USER, judge, today)
    assert result["queued"] == 12 and all(statuses()[x["isbn13"]] == "done" for x in many), result
    print("실패 후 재시도 OK (판단 실패한 책은 대기로 남고 다시 처리, 받다 실패한 달은 다시 받음)")


def check_migration_twice() -> None:
    db.migrate()
    db.migrate()
    assert hs.pending_arrivals(USER) == [] and statuses()
    print("마이그레이션 OK (003을 여러 번 실행해도 기록 유지)")


if __name__ == "__main__":
    try:
        db.migrate()
        set_profile(libraries=[{"lib_code": LIB, "lib_name": "테스트도서관", "priority": 1}],
                    interests={"kdc": [], "keywords": []},
                    read_books=[], wishlist=[], loans=[])
        with mock.patch.object(requests, "get", side_effect=no_network), \
             mock.patch.object(requests, "post", side_effect=no_network), \
             mock.patch.object(library_api, "call", side_effect=fake_call):
            check_config()
            check_default_off()
            os.environ["NEXTBOOK_LIVE_ARRIVALS"] = "1"
            check_baseline_stop_month()
            check_new_library_baseline_all_or_nothing()
            check_filter()
            check_limit_and_carry()
            check_failure_retry()
            check_migration_twice()
        print("모두 통과")
    finally:
        os.environ.pop("NEXTBOOK_LIVE_ARRIVALS", None)
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
