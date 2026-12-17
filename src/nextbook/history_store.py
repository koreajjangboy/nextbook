"""실행 중에 쌓이는 이력 저장소.

- 판단 기록 (decisions): 이미 알린 책 침묵, 반복 한도, 알림함, 실행 기록
- 승인 요청 (approvals): 외부 행동 승인 대기. 거절은 두 가지 범위
  (이 행동만 → 같은 행동 재제안 금지 / 이 책 관심 없음 → 같은 책 재알림 금지)
- 처리한 이벤트 (processed_events): 같은 이벤트 중복 처리 방지
- 대출 가능 상태 (availability_snapshots): '대출 불가 → 가능' 변화 감지
- 본 신착 (seen_arrivals): 기준선, 이미 본 책에서 멈추기, 하루 판단 상한과 다음 날 이월
"""

from psycopg.types.json import Jsonb

from nextbook.db import connect

DECISIONS = ("act", "hold", "silent", "digest")
NOTIFIED = ("act", "digest")  # 사용자에게 실제로 알린 결정
REJECT_SCOPES = ("action", "book")  # 거절 범위: 이 행동만 / 이 책 관심 없음


# ---------------------------------------------------------------- 판단 기록


def record_decision(user_id: str, event_type: str, decision: str, reason: str, *,
                    event_id: str | None = None, isbn13: str | None = None,
                    lib_code: str | None = None, detail: dict | None = None) -> int:
    """판단 결과와 근거를 남기고 기록 id를 돌려준다."""
    if decision not in DECISIONS:
        raise ValueError(f"decision은 {DECISIONS} 중 하나: {decision!r}")
    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO decisions (user_id, event_id, event_type, isbn13, lib_code,
                                   decision, reason, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
            """,
            (user_id, event_id, event_type, isbn13, lib_code, decision, reason,
             Jsonb(detail or {})),
        ).fetchone()
    return row["id"]


def notification_count(user_id: str, isbn13: str) -> int:
    """이 책을 사용자에게 알린 횟수 (개입 + 묶음)."""
    with connect() as conn:
        row = conn.execute(
            """
            SELECT count(*) AS n FROM decisions
            WHERE user_id = %s AND isbn13 = %s AND decision = ANY(%s)
            """,
            (user_id, isbn13, list(NOTIFIED)),
        ).fetchone()
    return row["n"]


def recent_decisions(user_id: str, limit: int = 50, decision: str | None = None) -> list[dict]:
    """최근 판단 목록 (알림함 화면, 실행 기록 내보내기)."""
    with connect() as conn:
        return conn.execute(
            """
            SELECT * FROM decisions
            WHERE user_id = %s AND (%s::text IS NULL OR decision = %s)
            ORDER BY created_at DESC, id DESC LIMIT %s
            """,
            (user_id, decision, decision, limit),
        ).fetchall()


def decisions_for_book(user_id: str, isbn13: str, limit: int = 10) -> list[dict]:
    """이 책에 대한 최근 판단 기록."""
    with connect() as conn:
        return conn.execute(
            """
            SELECT id, event_id, event_type, lib_code, decision, reason, created_at
            FROM decisions WHERE user_id = %s AND isbn13 = %s
            ORDER BY created_at DESC, id DESC LIMIT %s
            """,
            (user_id, isbn13, limit),
        ).fetchall()


def decision_counts(user_id: str, since_days: int = 7) -> dict[str, int]:
    """최근 N일 동안의 결정별 건수 (알림 피로도 판단용)."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT decision, count(*) AS n FROM decisions
            WHERE user_id = %s AND created_at >= now() - make_interval(days => %s)
            GROUP BY decision
            """,
            (user_id, since_days),
        ).fetchall()
    return {d: 0 for d in DECISIONS} | {r["decision"]: r["n"] for r in rows}


# ---------------------------------------------------------------- 승인 요청


def approvals_for_book(user_id: str, isbn13: str) -> list[dict]:
    """이 책에 대한 승인 요청과 결과."""
    with connect() as conn:
        return conn.execute(
            """
            SELECT id, action, status, note, requested_at, decided_at FROM approvals
            WHERE user_id = %s AND isbn13 = %s ORDER BY requested_at DESC
            """,
            (user_id, isbn13),
        ).fetchall()


def request_approval(user_id: str, action: str, *, isbn13: str | None = None,
                     decision_id: int | None = None, payload: dict | None = None) -> int:
    """외부 행동을 승인 대기 상태로 남기고 요청 id를 돌려준다."""
    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO approvals (user_id, decision_id, action, isbn13, payload)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
            """,
            (user_id, decision_id, action, isbn13, Jsonb(payload or {})),
        ).fetchone()
    return row["id"]


def decide_approval(approval_id: int, approved: bool, note: str | None = None,
                    reject_scope: str = "action") -> dict:
    """승인 또는 거절을 기록한다. 이미 결정된 요청이면 ValueError.

    거절이면 범위를 payload.reject_scope에 남긴다:
    - "action": 이 행동만 거절 → 이 책에 같은 행동을 다시 제안하지 않음 (알림은 계속)
    - "book": 이 책은 관심 없음 → 이 책의 추천 이벤트를 사전 필터에서 침묵 (rejected_before)
    """
    if not approved and reject_scope not in REJECT_SCOPES:
        raise ValueError(f"reject_scope는 {REJECT_SCOPES} 중 하나: {reject_scope!r}")
    extra = {} if approved else {"reject_scope": reject_scope}
    with connect() as conn:
        row = conn.execute(
            """
            UPDATE approvals SET status = %s, note = %s, decided_at = now(), payload = payload || %s
            WHERE id = %s AND status = 'pending' RETURNING *
            """,
            ("approved" if approved else "rejected", note, Jsonb(extra), approval_id),
        ).fetchone()
    if row is None:
        raise ValueError(f"대기 중인 승인 요청이 아님: {approval_id}")
    return row


def get_approval(approval_id: int) -> dict | None:
    with connect() as conn:
        return conn.execute("SELECT * FROM approvals WHERE id = %s", (approval_id,)).fetchone()


def record_action_result(approval_id: int, result: dict) -> None:
    """승인된 행동을 실행한 결과를 요청의 payload.result에 남긴다."""
    with connect() as conn:
        conn.execute(
            "UPDATE approvals SET payload = payload || %s WHERE id = %s",
            (Jsonb({"result": result}), approval_id),
        )


def pending_approvals(user_id: str) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM approvals WHERE user_id = %s AND status = 'pending' ORDER BY requested_at",
            (user_id,),
        ).fetchall()


def book_dismissed(user_id: str, isbn13: str) -> bool:
    """사용자가 이 책을 '관심 없음'으로 거절했는지 (사전 필터 rejected_before).
    reject_scope가 없는 거절은 범위를 나누기 전(책 단위로 처리하던 때) 기록이라 책 단위로 본다."""
    with connect() as conn:
        row = conn.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM approvals
                WHERE user_id = %s AND isbn13 = %s AND status = 'rejected'
                  AND coalesce(payload->>'reject_scope', 'book') = 'book'
            ) AS dismissed
            """,
            (user_id, isbn13),
        ).fetchone()
    return row["dismissed"]


def rejected_actions(user_id: str, isbn13: str) -> list[str]:
    """이 책에 대해 거절한 행동 목록 (범위와 상관없이, 다시 제안하지 않을 행동)."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT action FROM approvals
            WHERE user_id = %s AND isbn13 = %s AND status = 'rejected' ORDER BY action
            """,
            (user_id, isbn13),
        ).fetchall()
    return [r["action"] for r in rows]


def was_rejected(user_id: str, isbn13: str, action: str | None = None) -> bool:
    """이 책(과 행동)에 대한 요청을 사용자가 거절한 적이 있는지 (범위와 상관없이)."""
    with connect() as conn:
        row = conn.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM approvals
                WHERE user_id = %s AND isbn13 = %s AND status = 'rejected'
                  AND (%s::text IS NULL OR action = %s)
            ) AS rejected
            """,
            (user_id, isbn13, action, action),
        ).fetchone()
    return row["rejected"]


# ---------------------------------------------------------------- 처리한 이벤트


def mark_event_processed(user_id: str, event_id: str) -> bool:
    """이벤트를 처리했다고 표시한다. 처음이면 True, 이미 처리한 이벤트면 False."""
    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO processed_events (user_id, event_id) VALUES (%s, %s)
            ON CONFLICT DO NOTHING RETURNING event_id
            """,
            (user_id, event_id),
        ).fetchone()
    return row is not None


def reset_events(user_id: str, event_ids: list[str]) -> int:
    """이벤트를 다시 처리할 수 있게 처리 기록과 그 이벤트의 판단·승인 기록을 지운다.

    같은 시나리오를 설정만 바꿔 다시 돌릴 때(개인화 비교 데모) 쓴다. 지운 처리 기록 수를 돌려준다.
    """
    if not event_ids:
        return 0
    with connect() as conn:
        conn.execute(
            """
            DELETE FROM approvals WHERE user_id = %s AND decision_id IN (
                SELECT id FROM decisions WHERE user_id = %s AND event_id = ANY(%s))
            """,
            (user_id, user_id, event_ids),
        )
        conn.execute(
            "DELETE FROM decisions WHERE user_id = %s AND event_id = ANY(%s)",
            (user_id, event_ids),
        )
        cur = conn.execute(
            "DELETE FROM processed_events WHERE user_id = %s AND event_id = ANY(%s)",
            (user_id, event_ids),
        )
        return cur.rowcount


def is_event_processed(user_id: str, event_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM processed_events WHERE user_id = %s AND event_id = %s",
            (user_id, event_id),
        ).fetchone()
    return row is not None


# ---------------------------------------------------------------- 대출 가능 상태


def get_availability(user_id: str, lib_code: str, isbn13: str) -> dict | None:
    with connect() as conn:
        return conn.execute(
            """
            SELECT * FROM availability_snapshots
            WHERE user_id = %s AND lib_code = %s AND isbn13 = %s
            """,
            (user_id, lib_code, isbn13),
        ).fetchone()


def update_availability(user_id: str, lib_code: str, isbn13: str,
                        has_book: bool | None, loan_available: bool | None) -> dict:
    """새 상태를 저장하고, 이전 상태와 '대출 가능해짐' 여부를 돌려준다."""
    previous = get_availability(user_id, lib_code, isbn13)
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO availability_snapshots (user_id, lib_code, isbn13, has_book, loan_available)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (user_id, lib_code, isbn13) DO UPDATE
            SET has_book = EXCLUDED.has_book, loan_available = EXCLUDED.loan_available,
                checked_at = now()
            """,
            (user_id, lib_code, isbn13, has_book, loan_available),
        )
    was_available = bool(previous and previous["loan_available"])
    return {
        "previous": previous,
        "became_available": bool(loan_available) and not was_available,
    }


# ---------------------------------------------------------------- 신착: 본 책과 대기열


def library_has_seen_arrivals(user_id: str, lib_code: str) -> bool:
    """이 도서관의 신착을 본 적이 있는지 (없으면 처음 보는 도서관 → 기준선만 잡음)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM seen_arrivals WHERE user_id = %s AND lib_code = %s LIMIT 1",
            (user_id, lib_code),
        ).fetchone()
    return row is not None


def seen_arrival_isbns(user_id: str, lib_code: str) -> set[str]:
    """이 도서관에서 이미 본 신착 ISBN (상태와 상관없이). '이미 본 책에서 멈추기'에 쓴다."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT isbn13 FROM seen_arrivals WHERE user_id = %s AND lib_code = %s",
            (user_id, lib_code),
        ).fetchall()
    return {r["isbn13"] for r in rows}


def add_seen_arrivals(user_id: str, lib_code: str, lib_name: str | None,
                      books_by_month: dict[str, list[dict]], status: str, queued_on) -> int:
    """본 신착을 한 트랜잭션으로 기록한다 (중간에 실패하면 하나도 남지 않음).
    status는 'baseline'(기준선, 알리지 않음) 또는 'pending'(처리 대기). 새로 넣은 줄 수를 돌려준다.
    이미 있는 책은 그대로 둔다."""
    if status not in ("baseline", "pending"):
        raise ValueError(f"status는 baseline 또는 pending: {status!r}")
    added = 0
    with connect() as conn:
        for month, books in books_by_month.items():
            for book in books:
                if not book.get("isbn13"):
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO seen_arrivals (user_id, lib_code, isbn13, lib_name, month, reg_date,
                                               book, status, queued_on)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (user_id, lib_code, book["isbn13"], lib_name, month, book.get("reg_date"),
                     Jsonb(book), status, queued_on),
                )
                added += cur.rowcount
    return added


def pending_arrivals(user_id: str) -> list[dict]:
    """처리 대기 중인 신착. 먼저 대기에 들어간 날부터, 같은 날이면 최근 등록일부터."""
    with connect() as conn:
        return conn.execute(
            """
            SELECT * FROM seen_arrivals WHERE user_id = %s AND status = 'pending'
            ORDER BY queued_on, reg_date DESC NULLS LAST, lib_code, isbn13
            """,
            (user_id,),
        ).fetchall()


def finish_arrival(user_id: str, lib_code: str, isbn13: str, status: str, on,
                   llm_judged: bool = False) -> None:
    """대기 중인 신착을 'filtered' 또는 'done'으로 바꾼다. on은 처리한 날짜(KST)."""
    if status not in ("filtered", "done"):
        raise ValueError(f"status는 filtered 또는 done: {status!r}")
    with connect() as conn:
        conn.execute(
            """
            UPDATE seen_arrivals SET status = %s, judged_on = %s, llm_judged = %s
            WHERE user_id = %s AND lib_code = %s AND isbn13 = %s AND status = 'pending'
            """,
            (status, on, llm_judged, user_id, lib_code, isbn13),
        )


def arrivals_judged_on(user_id: str, on) -> int:
    """이 날(KST) LLM 판단까지 간 신착 수 (하루 판단 상한에 셈)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT count(*) AS n FROM seen_arrivals WHERE user_id = %s AND judged_on = %s AND llm_judged",
            (user_id, on),
        ).fetchone()
    return row["n"]
