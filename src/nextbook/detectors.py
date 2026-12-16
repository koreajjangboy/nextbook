"""실시간 감지기: 정보나루와 프로필을 확인해 이벤트를 만든다.

만든 이벤트는 재생기와 같은 처리 흐름(replay.process)을 거친다.
- 신착 입고: 주 이용 도서관의 이번 달 신착 (newArrivalBook)
- 찜한 책 대출 가능: 도서관별 대출 가능 여부를 이전 상태와 비교 (bookExist)
- 반납 기한 임박: 프로필의 대출 중인 책, 반납일 3일 전(D-3)과 1일 전(D-1)
인기 순위 변화(popularity_change)는 재생 시나리오에서만 쓴다.

실행: uv run python -m nextbook.detectors [user_id]
"""

import sys
from datetime import date, timedelta

from nextbook import history_store, library_api, profile_store
from nextbook.events import make_event_id, now_iso, today_kst

DUE_SOON_STAGES = (3, 1)  # 반납일 D-3, D-1에 한 번씩


def _event(user_id: str, event_type: str, event_id: str, payload: dict) -> dict:
    return {
        "event_id": event_id,
        "user_id": user_id,
        "type": event_type,
        "occurred_at": now_iso(),
        "source": "live",
        "payload": payload,
    }


def _book_from_entry(entry: dict) -> dict:
    """프로필의 책 항목({isbn13, title})을 이벤트의 책 정보 형식으로 바꾼다."""
    return {"isbn13": entry["isbn13"], "bookname": entry.get("title") or entry["isbn13"]}


ARRIVAL_LOOKBACK_DAYS = 3  # 하루 한 번 감지하므로, 며칠 놓쳐도 되도록 여유를 둔다


def detect_new_arrivals(profile: dict, month: str | None = None,
                        today: date | None = None) -> list[dict]:
    """주 이용 도서관마다 최근 며칠 사이 등록된 신착 도서를 이벤트로 만든다.

    같은 책은 event_id가 같으므로 이미 처리했으면 처리 흐름에서 건너뛴다.
    신착 정보를 주지 않는 도서관이 있어도 다른 도서관은 계속 본다.
    """
    user_id = profile["user_id"]
    since = ((today or today_kst()) - timedelta(days=ARRIVAL_LOOKBACK_DAYS)).isoformat()
    events = []
    for lib in profile["libraries"]:
        lib_code = lib["lib_code"]
        try:
            books = library_api.new_arrivals(lib_code, month, since=since)
        except library_api.LibraryAPIError as e:
            print(f"  신착 감지 건너뜀 ({lib.get('lib_name') or lib_code}): {e}")
            continue
        for book in books:
            if not book.get("isbn13"):
                continue
            events.append(_event(
                user_id, "new_arrival",
                make_event_id("new_arrival", lib_code, book["isbn13"]),
                {"lib_code": lib_code, "lib_name": lib.get("lib_name"), "book": book},
            ))
    return events


def detect_wishlist_available(profile: dict, today: date | None = None) -> list[dict]:
    """찜한 책이 주 이용 도서관에서 '대출 불가 → 가능'으로 바뀌면 이벤트를 만든다.

    대출 가능 여부는 정보나루 기준 조회일 전날 상태다. 상태는 매번 저장해 다음 비교에 쓴다.
    """
    user_id = profile["user_id"]
    today = today or today_kst()
    events = []
    for lib in profile["libraries"]:
        lib_code = lib["lib_code"]
        for entry in profile["wishlist"]:
            status = library_api.book_exists(lib_code, entry["isbn13"])
            change = history_store.update_availability(
                user_id, lib_code, entry["isbn13"], status["has_book"], status["loan_available"])
            if not change["became_available"]:
                continue
            previous = change["previous"]
            events.append(_event(
                user_id, "wishlist_available",
                # 날짜를 넣어, 나중에 다시 대출 중이 됐다가 풀리면 새 이벤트가 되게 한다.
                make_event_id("wishlist_available", lib_code, entry["isbn13"], today.isoformat()),
                {
                    "lib_code": lib_code,
                    "lib_name": lib.get("lib_name"),
                    "book": _book_from_entry(entry),
                    "has_book": status["has_book"],
                    "loan_available": status["loan_available"],
                    "previous_loan_available": previous["loan_available"] if previous else None,
                    "basis": status["basis"],
                },
            ))
    return events


def detect_due_soon(profile: dict, today: date | None = None) -> list[dict]:
    """대출 중인 책의 반납일이 3일 이내(D-3 단계)·1일 이내(D-1 단계)가 되면 이벤트를 만든다.

    단계마다 event_id가 하나라서 같은 단계 알림은 한 번만 처리된다.
    감지기를 하루 건너뛰어도 단계 안에 들어 있으면 놓치지 않는다.
    """
    user_id = profile["user_id"]
    today = today or today_kst()
    events = []
    for loan in profile["loans"]:
        if not loan.get("due_date"):
            continue
        days_left = (date.fromisoformat(loan["due_date"]) - today).days
        stage = next((s for s in sorted(DUE_SOON_STAGES) if days_left <= s), None)
        if stage is None or days_left < 0:
            continue  # 아직 멀었거나 이미 지남 (연체 알림은 범위 밖)
        events.append(_event(
            user_id, "due_soon",
            make_event_id("due_soon", loan["isbn13"], loan["due_date"], f"D-{stage}"),
            {
                "lib_code": loan.get("lib_code"),
                "book": _book_from_entry(loan),
                "due_date": loan["due_date"],
                "days_left": days_left,
                "stage": f"D-{stage}",
            },
        ))
    return events


def detect_all(user_id: str = "sample", today: date | None = None) -> list[dict]:
    """모든 감지기를 돌린다. 정보나루 호출이 실패한 감지기는 건너뛰고 나머지는 계속한다."""
    profile = profile_store.load_profile(user_id)
    if profile is None:
        raise ValueError(f"프로필 없음: {user_id}")
    today = today or today_kst()
    runs = (
        ("신착 입고", lambda: detect_new_arrivals(profile, today.strftime("%Y-%m"), today)),
        ("찜한 책 대출 가능", lambda: detect_wishlist_available(profile, today)),
        ("반납 기한", lambda: detect_due_soon(profile, today)),
    )
    events: list[dict] = []
    for name, run in runs:
        try:
            events += run()
        except library_api.LibraryAPIError as e:
            print(f"  {name} 감지 건너뜀: {e}")
    return events


def main() -> None:
    from nextbook.replay import process

    user_id = sys.argv[1] if len(sys.argv) > 1 else "sample"
    print(f"실시간 감지: user={user_id}, {today_kst().isoformat()} (KST)")
    from nextbook import judge, prefilter

    report = process(detect_all(user_id), handler=prefilter.make_handler(judge.make_handler()))
    print(report.summary())


if __name__ == "__main__":
    main()
