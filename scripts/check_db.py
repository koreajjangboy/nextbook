"""Step 1-4 완료 확인: 프로필·이력 저장소가 실제 PostgreSQL에서 동작하는지 검사한다.

임시 스키마를 만들어 그 안에서만 쓰고, 끝나면 지운다. 실제 데이터는 건드리지 않는다.
실행: uv run python scripts/check_db.py
"""

import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

from nextbook import db, history_store as hs, profile_store as ps  # noqa: E402


def main() -> None:
    print("마이그레이션:", db.migrate(), "스키마:", SCHEMA)

    # 프로필: 초기 데이터로 생성 → 저장 → 다시 읽기
    profile = ps.load_profile("sample")
    assert profile and profile["user_id"] == "sample"
    profile["alert_level"] = "quiet"
    ps.save_profile(profile)
    assert ps.load_profile("sample")["alert_level"] == "quiet"
    ps.add_book("sample", "wishlist", {"isbn13": "9780000000001", "title": "테스트 책"})
    ps.add_book("sample", "wishlist", {"isbn13": "9780000000001", "title": "테스트 책(수정)"})
    wishlist = ps.load_profile("sample")["wishlist"]
    assert len(wishlist) == 1 and wishlist[0]["title"] == "테스트 책(수정)"
    ps.remove_book("sample", "wishlist", "9780000000001")
    assert ps.load_profile("sample")["wishlist"] == []
    try:
        ps.save_profile({**profile, "alert_level": "loud"})
        raise AssertionError("잘못된 alert_level이 저장됨")
    except ps.ProfileError:
        pass
    print("프로필 저장소 OK")

    # 판단 기록과 알림 횟수
    isbn = "9780000000002"
    d1 = hs.record_decision("sample", "new_arrival", "act", "목표 주제와 일치", isbn13=isbn, event_id="e1")
    hs.record_decision("sample", "new_arrival", "digest", "급하지 않음", isbn13=isbn, event_id="e2")
    hs.record_decision("sample", "new_arrival", "silent", "이미 알림", isbn13=isbn, event_id="e3")
    assert hs.notification_count("sample", isbn) == 2
    assert len(hs.recent_decisions("sample")) == 3
    assert len(hs.recent_decisions("sample", decision="silent")) == 1
    print("판단 기록 OK")

    # 승인 요청 → 거절
    a = hs.request_approval("sample", "reservation_guide", isbn13=isbn, decision_id=d1)
    assert len(hs.pending_approvals("sample")) == 1
    row = hs.decide_approval(a, approved=False, note="이번 주는 바쁨")
    assert row["status"] == "rejected" and row["payload"]["reject_scope"] == "action", row  # 기본은 이 행동만
    assert hs.was_rejected("sample", isbn) and hs.was_rejected("sample", isbn, "reservation_guide")
    assert not hs.was_rejected("sample", isbn, "email_draft")
    assert hs.rejected_actions("sample", isbn) == ["reservation_guide"]
    assert not hs.book_dismissed("sample", isbn), "이 행동만 거절하면 책은 계속 알림"
    b = hs.request_approval("sample", "email_draft", isbn13=isbn, decision_id=d1)
    assert hs.decide_approval(b, approved=False, reject_scope="book")["payload"]["reject_scope"] == "book"
    assert hs.book_dismissed("sample", isbn)
    assert hs.rejected_actions("sample", isbn) == ["email_draft", "reservation_guide"]
    c = hs.request_approval("sample", "email_draft", isbn13="9780000000098", decision_id=d1)
    with db.connect() as conn:  # 범위를 나누기 전 거절 기록(reject_scope 없음)은 책 단위로 봄
        conn.execute("UPDATE approvals SET status = 'rejected' WHERE id = %s", (c,))
    assert hs.book_dismissed("sample", "9780000000098")
    try:
        hs.request_approval("sample", "email_draft", isbn13=isbn, decision_id=d1)
        hs.decide_approval(hs.pending_approvals("sample")[0]["id"], approved=False, reject_scope="all")
        raise AssertionError("모르는 거절 범위가 저장됨")
    except ValueError:
        pass
    try:
        hs.decide_approval(a, approved=True)
        raise AssertionError("이미 결정된 요청이 다시 바뀜")
    except ValueError:
        pass
    print("승인 요청 OK")

    # 이벤트 중복 처리 방지
    assert hs.mark_event_processed("sample", "e1") is True
    assert hs.mark_event_processed("sample", "e1") is False
    assert hs.is_event_processed("sample", "e1")
    print("처리한 이벤트 OK")

    # 대출 가능 상태 변화
    assert hs.update_availability("sample", "111", isbn, True, False)["became_available"] is False
    assert hs.update_availability("sample", "111", isbn, True, True)["became_available"] is True
    assert hs.update_availability("sample", "111", isbn, True, True)["became_available"] is False
    print("대출 가능 상태 OK")


if __name__ == "__main__":
    try:
        main()
        print("모두 통과")
    finally:
        try:
            with db.connect() as conn:
                conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        except db.DatabaseNotConfigured:
            pass
