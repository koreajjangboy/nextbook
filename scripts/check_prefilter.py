"""Step 2-2 완료 확인: 사전 필터가 규칙마다 침묵을 결정하고, 통과한 이벤트만 다음 단계로 넘기는지 검사한다.

임시 DB 스키마에서만 쓰고 끝나면 지운다. 정보나루와 LLM은 부르지 않는다.
실행: uv run python scripts/check_prefilter.py
"""

import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

from nextbook import db, history_store as hs, prefilter, profile_store as ps, replay  # noqa: E402
from nextbook.events import validate  # noqa: E402

# 테스트용 가짜 ISBN (978000000xxxx)
READ, WISH, LOAN, FRESH, EXAM, TOPIC, KEYWORD, REJECTED = (f"97800000001{i:02d}" for i in range(8))
_seq = iter(range(1000))


def event(event_type: str, isbn: str, **extra) -> dict:
    book = {"isbn13": isbn, "bookname": f"책{isbn[-2:]}", **extra.pop("book", {})}
    payload = {"lib_code": "111", "book": book}
    payload |= {
        "wishlist_available": {"loan_available": True},
        "due_soon": {"due_date": "2026-12-18", "days_left": 3},
        "popularity_change": {"rank": 3, "previous_rank": 40, "basis": "2026-12"},
        "finished_reading": {"finished_on": "2026-12-15"},
    }.get(event_type, {})
    return {"event_id": f"e{next(_seq)}", "user_id": "sample", "type": event_type,
            "occurred_at": "2026-12-15T09:00:00+09:00", "source": "replay", "payload": payload | extra}


def rule_of(raw: dict) -> str | None:
    verdict = prefilter.check(validate(raw), ps.load_profile("sample"))
    return verdict.rule if verdict else None


def main() -> None:
    db.migrate()
    profile = ps.load_profile("sample")
    ps.save_profile({
        **profile,
        "read_books": [{"isbn13": READ, "title": "읽은 책"}],
        "wishlist": [{"isbn13": WISH, "title": "찜한 책"}, {"isbn13": LOAN, "title": "찜했고 대출 중"}],
        "loans": [{"isbn13": LOAN, "title": "대출 중", "due_date": "2026-12-18"}],
        "exclude": {"add_code": ["5", "6"], "dtl_kdc": ["81"], "keywords": ["수험서"]},
    })

    cases = [
        ("이미 읽은 책", event("new_arrival", READ), "already_read"),
        ("학습참고서(부가기호 5)", event("new_arrival", EXAM, book={"addition_symbol": "53710"}), "excluded"),
        ("제외 주제(KDC 81x)", event("new_arrival", TOPIC, book={"class_no": "813.6"}), "excluded"),
        ("제외 키워드", event("new_arrival", KEYWORD, book={"bookname": "AI 수험서"}), "excluded"),
        ("반납한 책의 기한 알림", event("due_soon", READ), "already_returned"),
        ("찜 해제한 책", event("wishlist_available", FRESH), "not_in_wishlist"),
        ("이미 대출 중인 찜한 책", event("wishlist_available", LOAN), "already_borrowed"),
        ("새 책 (통과)", event("new_arrival", FRESH), None),
        ("찜한 책 대출 가능 (통과)", event("wishlist_available", WISH), None),
        ("대출 중인 책 기한 (통과)", event("due_soon", LOAN), None),
        ("다 읽음 (통과, 읽은 책 규칙 무시)", event("finished_reading", READ), None),
        ("인기 순위 변화 (통과)", event("popularity_change", FRESH), None),
    ]
    for name, raw, expected in cases:
        assert rule_of(raw) == expected, (name, rule_of(raw), expected)
    print(f"규칙별 판정 OK ({len(cases)}건: 읽은 책, 제외 조건 3종, 이미 해결된 건 3종, 통과 5종)")

    # 거절: '이 행동만'은 책 알림을 막지 않고, '이 책 관심 없음'이면 침묵
    d = hs.record_decision("sample", "new_arrival", "hold", "애매함", isbn13=REJECTED)
    a = hs.request_approval("sample", "email_draft", isbn13=REJECTED, decision_id=d)
    hs.decide_approval(a, approved=False)
    assert rule_of(event("new_arrival", REJECTED)) is None
    a = hs.request_approval("sample", "reservation_guide", isbn13=REJECTED, decision_id=d)
    hs.decide_approval(a, approved=False, reject_scope="book")
    assert rule_of(event("new_arrival", REJECTED)) == "rejected_before"
    assert rule_of(event("finished_reading", REJECTED)) is None  # 사용자 자신의 일은 거절과 무관

    hs.record_decision("sample", "new_arrival", "act", "알림", isbn13=FRESH)
    assert rule_of(event("new_arrival", FRESH)) == "repeat_limit"          # 신착 한도 1번
    assert rule_of(event("wishlist_available", WISH)) is None
    for _ in range(3):
        hs.record_decision("sample", "wishlist_available", "digest", "묶음 알림", isbn13=WISH)
    assert rule_of(event("wishlist_available", WISH)) == "repeat_limit"    # 찜한 책 한도 3번
    hs.record_decision("sample", "due_soon", "act", "D-3", isbn13=LOAN)
    assert rule_of(event("due_soon", LOAN)) is None                        # 반납 기한은 한도 없음
    print("거절한 책·반복 한도 OK (이 행동만 거절은 통과·이 책 관심 없음은 침묵, 신착 1번, 찜한 책 3번, 반납 기한 제한 없음)")

    ps.save_profile({**ps.load_profile("sample"), "alert_level": "quiet"})
    other = "9780000000199"
    assert rule_of(event("popularity_change", other)) == "quiet_mode"
    assert rule_of(event("new_arrival", other)) is None
    ps.save_profile({**ps.load_profile("sample"), "alert_level": "normal"})
    print("알림 강도 '조용' OK (인기 순위 변화만 침묵)")

    # 처리 흐름: 침묵은 기록하고 끝, 통과만 다음 단계로
    passed: list[str] = []
    events = [event("new_arrival", READ), event("new_arrival", "9780000000200"),
              event("new_arrival", EXAM, book={"addition_symbol": "63710"})]
    report = replay.process(events, prefilter.make_handler(lambda e: passed.append(e.isbn13)))
    assert len(report.handled) == 3 and passed == ["9780000000200"], (report, passed)
    silent = hs.recent_decisions("sample", decision="silent")
    rules = sorted(r["detail"]["rule"] for r in silent if r["event_id"] in {e["event_id"] for e in events})
    assert rules == ["already_read", "excluded"], rules
    assert all(r["reason"] for r in silent)
    print("처리 흐름 OK (침묵 2건 근거와 함께 기록, 통과 1건만 다음 단계로)")


if __name__ == "__main__":
    try:
        main()
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
