"""실시간 감지기: 정보나루와 프로필을 확인해 이벤트를 만든다.

만든 이벤트는 재생기와 같은 처리 흐름(replay.process)을 거친다.
- 신착 입고 (기본 꺼짐, NEXTBOOK_LIVE_ARRIVALS=1로 켬): 주 이용 도서관의 이번 달·지난달 신착
  (newArrivalBook). 기준선, 이미 본 책에서 멈추기, 관심 필터, 하루 판단 상한과 다음 날 이월
- 찜한 책 대출 가능: 도서관별 대출 가능 여부를 이전 상태와 비교 (bookExist). 책마다 이벤트 하나
- 반납 기한 임박: 프로필의 대출 중인 책, 반납일 3일 전(D-3)과 1일 전(D-1)
인기 순위 변화(popularity_change)는 재생 시나리오에서만 쓴다.

실행: uv run python -m nextbook.detectors [user_id]
"""

import sys
from datetime import date, timedelta

from nextbook import config, history_store, library_api, profile_store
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


# ---------------------------------------------------------------- 신착 (기본 꺼짐)
# 켜기: NEXTBOOK_LIVE_ARRIVALS=1. 흐름은 두 단계다.
# 1) collect_new_arrivals: 도서관마다 이번 달·지난달 신착을 최신순으로 받다가 이미 본 책이 나오면 멈추고,
#    새 책을 '본 책'(seen_arrivals)에 대기(pending)로 넣는다. 처음 보는 도서관은 기준선(baseline)만 잡는다.
#    등록일과 정보나루 반영 사이에 약 2주 시차가 있어 지난달 목록에도 새 책이 늦게 나타나므로 두 달을 본다.
# 2) process_arrival_queue: 대기 중인 책을 오래된 것부터 꺼내 관심 필터 → 처리 흐름(사전 필터 → 판단).
#    LLM 판단은 하루(KST) 상한까지, 나머지는 대기로 남아 다음 날 먼저 처리된다.


def arrival_months(today: date) -> list[str]:
    """신착을 확인할 달: 이번 달과 지난달 (yyyy-mm)."""
    last_month = today.replace(day=1) - timedelta(days=1)
    return [today.strftime("%Y-%m"), last_month.strftime("%Y-%m")]


def collect_new_arrivals(profile: dict, today: date | None = None) -> dict:
    """주 이용 도서관의 새 신착을 대기열에 넣는다. 신착 API만 부르고 LLM은 부르지 않는다.

    - 처음 보는 도서관: 두 달 신착을 모두 기준선으로만 기록 (알리지 않음). 한 달이라도 받지 못하면
      아무것도 기록하지 않아 다음 실행에서 다시 기준선을 잡는다.
    - 본 적 있는 도서관: 달마다 이미 본 책이 나오면 멈춤. 한 달을 받다 실패하면 그 달은 기록하지 않아
      다음 실행에서 처음부터 다시 받는다 (뒤쪽 책을 놓치지 않게).
    - 신착 정보를 주지 않는 도서관이 있어도 다른 도서관은 계속 본다.
    """
    user_id = profile["user_id"]
    today = today or today_kst()
    months = arrival_months(today)
    summary = {"baseline": 0, "queued": 0, "failed": []}
    for lib in profile.get("libraries", []):
        lib_code, lib_name = lib["lib_code"], lib.get("lib_name")
        label = lib_name or lib_code
        try:
            if not history_store.library_has_seen_arrivals(user_id, lib_code):
                books = {m: library_api.new_arrivals(lib_code, m) for m in months}
                n = history_store.add_seen_arrivals(user_id, lib_code, lib_name, books, "baseline", today)
                summary["baseline"] += n
                print(f"  신착 기준선 ({label}): {n}권을 본 책으로 기록, 알리지 않음")
                continue
            seen = history_store.seen_arrival_isbns(user_id, lib_code)
            for month in months:
                books = library_api.new_arrivals(
                    lib_code, month, stop_at=lambda b: b.get("isbn13") in seen)
                n = history_store.add_seen_arrivals(
                    user_id, lib_code, lib_name, {month: books}, "pending", today)
                seen |= {b["isbn13"] for b in books if b.get("isbn13")}
                summary["queued"] += n
        except library_api.LibraryAPIError as e:
            summary["failed"].append(lib_code)
            print(f"  신착 감지 건너뜀 ({label}): {e}")
    return summary


def _arrival_event(user_id: str, row: dict) -> dict:
    book = {**row["book"], "isbn13": row["isbn13"]}
    if not book.get("bookname"):
        book["bookname"] = row["isbn13"]
    return _event(
        user_id, "new_arrival",
        make_event_id("new_arrival", row["lib_code"], row["isbn13"]),
        {"lib_code": row["lib_code"], "lib_name": row.get("lib_name"), "book": book},
    )


def process_arrival_queue(user_id: str, judge_handler, today: date | None = None,
                          limit: int | None = None) -> dict:
    """대기 중인 신착을 처리한다. judge_handler는 사전 필터를 통과한 이벤트를 판단하는 처리기(LLM).

    - 관심 KDC·세부 KDC·키워드 어디에도 맞지 않으면 'filtered' (LLM에 보내지 않음, 상한에 세지 않음)
    - 오늘(KST) LLM 판단 수가 상한(limit, 기본 config.daily_judge_limit)에 닿으면 나머지는 대기로 둠
    - 처리 흐름이 예외 없이 끝난 책만 'done'. 실패하면 그 책과 남은 책은 대기로 남고 멈춘다
    """
    from nextbook import prefilter
    from nextbook.replay import process

    today = today or today_kst()
    limit = config.daily_judge_limit() if limit is None else limit
    profile = profile_store.load_profile(user_id) or {}
    interests = profile.get("interests")
    judged_today = history_store.arrivals_judged_on(user_id, today)
    summary = {"filtered": 0, "done": 0, "judged": 0, "deferred": 0, "error": None}

    reached = {"llm": False}

    def counting_judge(event):
        reached["llm"] = True
        return judge_handler(event)

    handler = prefilter.make_handler(counting_judge)
    for row in history_store.pending_arrivals(user_id):
        if not prefilter.matches_interests(row["book"], interests):
            history_store.finish_arrival(user_id, row["lib_code"], row["isbn13"], "filtered", today)
            summary["filtered"] += 1
            continue
        if summary["error"] or judged_today >= limit:
            summary["deferred"] += 1  # 다음 실행(다음 날)에 먼저 처리
            continue
        reached["llm"] = False
        try:
            report = process([_arrival_event(user_id, row)], handler)
        except Exception as e:  # 판단 실패: 완료로 표시하지 않고 대기로 남긴다
            summary["error"] = f"{row['isbn13']}: {e}"
            summary["deferred"] += 1
            print(f"  신착 처리 실패, 대기로 남김 ({row['isbn13']}): {e}")
            continue
        if report.rejected:
            summary["error"] = f"{row['isbn13']}: {report.rejected[0][1]}"
            summary["deferred"] += 1
            continue
        history_store.finish_arrival(user_id, row["lib_code"], row["isbn13"], "done", today,
                                     llm_judged=reached["llm"])
        summary["done"] += 1
        if reached["llm"]:
            judged_today += 1
            summary["judged"] += 1
    return summary


def run_new_arrivals(user_id: str, judge_handler, today: date | None = None) -> dict | None:
    """신착 감지가 켜져 있으면 모으고 처리한다. 꺼져 있으면 신착 API를 부르지 않고 None."""
    if not config.live_arrivals_enabled():
        return None
    profile = profile_store.load_profile(user_id)
    if profile is None:
        raise ValueError(f"프로필 없음: {user_id}")
    today = today or today_kst()
    collected = collect_new_arrivals(profile, today)
    processed = process_arrival_queue(user_id, judge_handler, today)
    return {**collected, **processed}


def detect_wishlist_available(profile: dict, today: date | None = None) -> list[dict]:
    """찜한 책이 주 이용 도서관에서 '대출 불가 → 가능'으로 바뀌면 이벤트를 만든다.

    책마다 이벤트는 하나다. 여러 도서관에서 빌릴 수 있으면 payload의 available_libraries에 모두 담아
    한 알림으로 알린다 (도서관마다 따로 보내면 두 번째부터는 중복으로 침묵해 그 도서관이 빠졌다).
    대출 가능 여부는 정보나루 기준 조회일 전날 상태다. 상태는 매번 저장해 다음 비교에 쓴다.
    """
    user_id = profile["user_id"]
    today = today or today_kst()
    libraries = sorted(profile["libraries"], key=lambda lib: lib.get("priority", 99))
    # 모두 조회한 뒤에 저장한다. 도중에 조회가 실패하면 저장된 상태가 그대로라 다음 실행에서 다시 감지한다.
    checked = [(entry, [(lib, library_api.book_exists(lib["lib_code"], entry["isbn13"])) for lib in libraries])
               for entry in profile["wishlist"]]
    events = []
    for entry, statuses in checked:
        available, became = [], []
        for lib, status in statuses:
            change = history_store.update_availability(
                user_id, lib["lib_code"], entry["isbn13"], status["has_book"], status["loan_available"])
            if status["loan_available"]:
                available.append({"lib_code": lib["lib_code"], "lib_name": lib.get("lib_name")})
            if change["became_available"]:
                became.append((lib, status, change["previous"]))
        if not became:
            continue
        lib, status, previous = became[0]  # 새로 빌릴 수 있게 된 곳 중 우선순위가 가장 높은 도서관
        events.append(_event(
            user_id, "wishlist_available",
            # 날짜를 넣어, 나중에 다시 대출 중이 됐다가 풀리면 새 이벤트가 되게 한다.
            make_event_id("wishlist_available", lib["lib_code"], entry["isbn13"], today.isoformat()),
            {
                "lib_code": lib["lib_code"],
                "lib_name": lib.get("lib_name"),
                "book": _book_from_entry(entry),
                "has_book": status["has_book"],
                "loan_available": status["loan_available"],
                "previous_loan_available": previous["loan_available"] if previous else None,
                "available_libraries": available,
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
    """찜한 책 대출 가능과 반납 기한 감지기를 돌린다. 정보나루 호출이 실패한 감지기는 건너뛴다.
    신착은 하루 판단 상한·대기열이 있어 따로 처리한다 (run_new_arrivals, 기본 꺼짐)."""
    profile = profile_store.load_profile(user_id)
    if profile is None:
        raise ValueError(f"프로필 없음: {user_id}")
    today = today or today_kst()
    runs = (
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
    today = today_kst()
    print(f"실시간 감지: user={user_id}, {today.isoformat()} (KST)")
    from nextbook import judge, prefilter

    judge_handler = judge.make_handler()
    report = process(detect_all(user_id, today), handler=prefilter.make_handler(judge_handler))
    print(report.summary())

    arrivals = run_new_arrivals(user_id, judge_handler, today)
    if arrivals is None:
        print("신착 감지 꺼짐 (켜려면 NEXTBOOK_LIVE_ARRIVALS=1)")
        return
    print(f"신착: 기준선 {arrivals['baseline']}권, 새로 대기 {arrivals['queued']}권, "
          f"관심 밖 {arrivals['filtered']}권, 처리 {arrivals['done']}권(LLM 판단 {arrivals['judged']}권), "
          f"다음으로 이월 {arrivals['deferred']}권")
    if arrivals["error"]:
        print(f"신착 처리 실패: {arrivals['error']}")
        sys.exit(1)


if __name__ == "__main__":
    main()
