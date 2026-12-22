"""Step 2-4: 추천 카드와 이번 주 묶음.

개입(act)·묶음(digest)으로 알리는 이벤트마다 카드를 만든다. 카드는 '바로 쓸 수 있는 결과물'이다.
  어떤 책인지 / 어느 도서관에서 / 지금 빌릴 수 있는지 / 왜 추천하는지
도서관·대출 정보는 모델이 지어낸 문장이 아니라 정보나루 응답에서 가져온다 (지어내지 않도록).
에이전트가 판단 중에 도구로 확인한 대출 사실이 있으면 그것을 쓰고(이유 문장과 같은 도서관), 없으면 코드가 직접 조회한다.
조회가 실패해도 카드는 만들고, 확인하지 못한 항목은 '확인 못 함'으로 남긴다.

이번 주 묶음(weekly_digest)은 최근 7일 카드를 도서관별로 모아
"이번 주 ○○도서관에서 빌릴 책 N권"으로 정리한다.

실행: uv run python -m nextbook.cards [user_id]   # 이번 주 묶음 출력
"""

from datetime import datetime, timedelta

from nextbook import history_store, library_api, nearby
from nextbook.events import KST, Event, now_iso
from nextbook.names import short_library_name

NEARBY_LIMIT = 3  # 근처 도서관은 가까운 순으로 최대 3곳


def _book_info(event: Event) -> dict:
    """이벤트의 책 정보에 빠진 항목(저자, 출판사, 주제분류)을 도서 상세로 채운다."""
    book = dict(event.payload.get("book", {}))
    if not all(book.get(k) for k in ("authors", "publisher", "class_no")):
        try:
            detail = library_api.book_detail(event.isbn13)
            book = {k: v for k, v in detail.items() if v} | {k: v for k, v in book.items() if v}
        except library_api.LibraryAPIError:
            pass
    return {
        "isbn13": event.isbn13,
        "title": book.get("bookname"),
        "authors": book.get("authors"),
        "publisher": book.get("publisher"),
        "class_no": book.get("class_no"),
        "class_nm": book.get("class_nm"),
    }


def _library_names(profile: dict) -> dict[str, str]:
    return {str(lib["lib_code"]): lib.get("lib_name") for lib in profile.get("libraries", [])
            if lib.get("lib_code")}


def _check(lib_code: str, isbn13: str) -> tuple[bool | None, bool | None]:
    try:
        status = library_api.book_exists(lib_code, isbn13)
        return status["has_book"], status["loan_available"]
    except library_api.LibraryAPIError:
        return None, None


def _nearby_entries(holding: list[dict], known: set[str], source: str) -> list[dict]:
    return [{"kind": "nearby", "lib_code": str(lib["lib_code"]), "lib_name": lib.get("lib_name"),
             "has_book": True, "loan_available": lib.get("loan_available"),
             "distance_km": lib.get("distance_km"), "source": source}
            for lib in [x for x in holding if str(x.get("lib_code")) not in known][:NEARBY_LIMIT]]


def _main_order(event: Event, profile: dict) -> list[str]:
    libs = []
    if event.lib_code:
        libs.append(str(event.lib_code))
    ordered = sorted(profile.get("libraries", []), key=lambda lib: lib.get("priority", 99))
    libs += [str(lib["lib_code"]) for lib in ordered if str(lib.get("lib_code")) not in libs]
    return libs


def _detected(event: Event) -> dict[str, str | None]:
    """감지기가 방금 '대출 가능'으로 확인한 도서관 {lib_code: lib_name} (찜한 책 대출 가능 이벤트의 여러 도서관)."""
    if event.type != "wishlist_available":
        return {}
    return {str(x["lib_code"]): x.get("lib_name") for x in event.payload.get("available_libraries") or []}


def _where_from_checked(event: Event, profile: dict, checked: dict) -> list[dict]:
    """에이전트가 도구로 확인한 사실로 도서관 목록을 만든다 (주 이용 도서관 순서 → 근처 도서관).
    찜한 책은 감지기가 확인한 나머지 도서관도 함께 담는다."""
    detected = _detected(event)
    names = {**detected, **_library_names(profile)}
    agent = checked.get("main") or {}
    main = {**{code: {"has_book": True, "loan_available": True} for code in detected}, **agent}
    order = _main_order(event, profile)
    codes = [c for c in order if c in main] + [c for c in main if c not in order]
    where = [{"kind": "main" if code in order else "other", "lib_code": code,
              "lib_name": names.get(code) or event.payload.get("lib_name"),
              "has_book": main[code]["has_book"], "loan_available": main[code]["loan_available"],
              "source": "agent" if code in agent else "detector"} for code in codes]
    where += _nearby_entries(checked.get("nearby") or [], {w["lib_code"] for w in where}, "agent")
    return where


def _where(event: Event, profile: dict, checked: dict | None = None) -> list[dict]:
    """카드에 보여 줄 도서관별 소장·대출 가능 여부.

    checked: 에이전트가 판단 중에 도구로 확인한 사실 ({"main": {lib_code: {...}}, "nearby": [...]}).
    - 에이전트가 빌릴 수 있는 곳을 확인했으면 그 사실만으로 카드를 만든다. 이유 문장과 같은 도서관이 나오도록
      (12/17 실제 모델: 에이전트는 근처 하늘도서관, 코드는 두 번째 주 이용 도서관 서울도서관을 골라 어긋남).
    - 아니면 코드가 주 이용 도서관(이벤트의 도서관 먼저) → 근처 도서관 순으로 찾되,
      에이전트가 이미 확인한 도서관은 다시 조회하지 않고 그 결과를 쓴다.
    """
    checked = checked or {}
    agent_main = checked.get("main") or {}
    agent_nearby = checked.get("nearby")
    if any(v.get("loan_available") for v in agent_main.values()) or \
            any(x.get("loan_available") for x in agent_nearby or []):
        return _where_from_checked(event, profile, checked)

    detected = _detected(event)
    names = {**detected, **_library_names(profile)}
    isbn = event.isbn13
    where = []
    for code in _main_order(event, profile):
        source = "code"
        if any(w["loan_available"] for w in where) and code not in detected:
            continue  # 빌릴 곳을 찾았으면 나머지 도서관은 조회하지 않음 (호출량 절약)
        if code in agent_main:
            has_book, available = agent_main[code]["has_book"], agent_main[code]["loan_available"]
            source = "agent"
        elif code == str(event.lib_code) and event.type == "wishlist_available":
            # 감지기가 방금 확인한 상태를 그대로 쓴다 (다시 조회하지 않음)
            has_book, available = True, bool(event.payload.get("loan_available"))
            source = "detector"
        elif code in detected:
            has_book, available, source = True, True, "detector"
        else:
            has_book, available = _check(code, isbn)
        where.append({"kind": "main", "lib_code": code, "lib_name": names.get(code) or event.payload.get("lib_name"),
                      "has_book": has_book, "loan_available": available, "source": source})

    if any(w["loan_available"] for w in where):
        return where
    known = {w["lib_code"] for w in where}
    if agent_nearby is not None:  # 에이전트가 이미 근처를 찾았으면 다시 찾지 않음
        return where + _nearby_entries(agent_nearby, known, "agent")
    point = profile.get("home_point")
    if point:
        try:
            radius = profile.get("nearby_radius_km", 3)
            found = nearby.find_nearby_available(isbn, point["lat"], point["lon"], radius)
            where += _nearby_entries(found["holding"], known, "code")
        except library_api.LibraryAPIError:
            pass
    return where


def _status(where: list[dict]) -> tuple[str, str, dict | None]:
    """카드 맨 위에 보여 줄 상태 한 줄과 가장 좋은 도서관."""
    def name(w):
        label = short_library_name(w["lib_name"]) or f"도서관 {w['lib_code']}"  # 'OO교육청' 뗀 이름
        return f"{label}({w['distance_km']}km)" if w.get("distance_km") is not None else label

    available = [w for w in where if w["loan_available"]]
    if available:
        best = available[0]
        if best["kind"] == "nearby":
            return "available", f"{name(best)}에서 바로 빌릴 수 있음 — 근처 도서관 (전날 기준)", best
        libs = " · ".join(dict.fromkeys(name(w) for w in available if w["kind"] != "nearby"))
        return "available", f"{libs}에서 바로 빌릴 수 있음 (전날 기준)", best
    held = [w for w in where if w["has_book"]]
    if held:
        return "on_loan", f"{name(held[0])}에 있지만 지금은 대출 중", held[0]
    if where and all(w["has_book"] is False for w in where):
        return "not_held", "주 이용 도서관과 근처에 소장한 곳이 없음", None
    return "unknown", "소장·대출 여부를 확인하지 못함", None


def build_card(event: Event, reason: str, evidence: list[str], profile: dict,
               checked: dict | None = None) -> dict:
    """알림용 카드. 이벤트 종류에 따라 보여 줄 내용이 다르다.
    checked: 에이전트가 도구로 확인한 대출 사실 (judge.checked_availability). 있으면 카드 도서관을 거기서 고른다."""
    card = {
        "event_type": event.type,
        "book": _book_info(event),
        "reason": reason,
        "evidence": evidence,
        "checked_at": now_iso(),
    }
    if event.type == "due_soon":
        # 반납 기한: 추천이 아니라 사용자 자신의 대출. 도서관 조회 없이 기한을 보여 준다.
        days = event.payload.get("days_left")
        card |= {"status": "due_soon", "due_date": event.payload.get("due_date"), "days_left": days,
                 "status_text": f"반납일 {event.payload.get('due_date')} (D-{days})", "where": []}
        return card
    if event.type == "finished_reading":
        card |= {"status": "finished", "status_text": f"{event.payload.get('finished_on')}에 다 읽음",
                 "where": []}
        return card

    where = _where(event, profile, checked)
    status, text, best = _status(where)
    card |= {"status": status, "status_text": text, "best": best, "where": where}
    return card


def format_card(card: dict) -> str:
    """콘솔·로그용 짧은 표시."""
    book = card["book"]
    head = f"『{book['title']}』" + (f" {book['authors']}" if book.get("authors") else "")
    return f"{head}\n      {card['status_text']}\n      이유: {card['reason']}"


# ---------------------------------------------------------------- 이번 주 묶음


def weekly_digest(user_id: str, days: int = 7, now: datetime | None = None) -> dict:
    """최근 며칠 동안 묶음(digest)으로 모은 카드를 도서관별로 정리한다."""
    now = now or datetime.now(KST)
    since = now - timedelta(days=days)
    rows = [r for r in history_store.recent_decisions(user_id, limit=500, decision="digest")
            if r["created_at"] >= since and (r.get("detail") or {}).get("card")]

    groups: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r["created_at"]):
        card = r["detail"]["card"]
        best = card.get("best")
        key = best["lib_code"] if best and best.get("loan_available") else "_later"
        group = groups.setdefault(key, {
            "lib_code": best["lib_code"] if key != "_later" else None,
            "lib_name": (short_library_name(best.get("lib_name")) or f"도서관 {best['lib_code']}")
                        if key != "_later" else None,
            "cards": [],
        })
        group["cards"].append({**card, "decision_id": r["id"]})

    # 빌릴 수 있는 책이 많은 도서관 먼저, '나중에 빌릴 책'은 맨 뒤
    ordered = sorted(groups.values(), key=lambda g: (g["lib_code"] is None, -len(g["cards"])))
    lines = []
    for g in ordered:
        titles = ", ".join(f"『{c['book']['title']}』" for c in g["cards"])
        if g["lib_code"]:
            lines.append(f"이번 주 {g['lib_name']}에서 빌릴 책 {len(g['cards'])}권: {titles}")
        else:
            lines.append(f"지금은 빌릴 수 없는 책(대출 중·미소장·확인 못 함) {len(g['cards'])}권: {titles}")
    return {
        "user_id": user_id,
        "period": {"from": since.isoformat(), "to": now.isoformat()},
        "count": len(rows),
        "groups": ordered,
        "summary": "\n".join(lines) if lines else "이번 주에 모아 둔 추천이 없습니다.",
    }


def main() -> None:
    """이번 주 묶음 출력: uv run python -m nextbook.cards [user_id]"""
    import sys

    sys.stdout.reconfigure(errors="replace")
    user_id = sys.argv[1] if len(sys.argv) > 1 else "sample"
    digest = weekly_digest(user_id)
    print(f"이번 주 묶음 ({user_id}, {digest['count']}권)")
    print(digest["summary"])


if __name__ == "__main__":
    main()
