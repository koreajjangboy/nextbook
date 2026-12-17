"""Step 2-4: 추천 카드와 이번 주 묶음.

개입(act)·묶음(digest)으로 알리는 이벤트마다 카드를 만든다. 카드는 '바로 쓸 수 있는 결과물'이다.
  어떤 책인지 / 어느 도서관에서 / 지금 빌릴 수 있는지 / 왜 추천하는지
도서관·대출 정보는 모델이 아니라 코드가 정보나루에서 직접 확인한다 (지어내지 않도록).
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


def _where(event: Event, profile: dict) -> list[dict]:
    """주 이용 도서관(이벤트의 도서관 먼저) → 그래도 못 빌리면 근처 도서관 순으로 소장·대출 가능 여부를 모은다."""
    names = _library_names(profile)
    isbn = event.isbn13
    libs = []
    if event.lib_code:
        libs.append(str(event.lib_code))
    ordered = sorted(profile.get("libraries", []), key=lambda lib: lib.get("priority", 99))
    libs += [str(lib["lib_code"]) for lib in ordered if str(lib.get("lib_code")) not in libs]

    where = []
    for code in libs:
        if code == str(event.lib_code) and event.type == "wishlist_available":
            # 감지기가 방금 확인한 상태를 그대로 쓴다 (다시 조회하지 않음)
            has_book, available = True, bool(event.payload.get("loan_available"))
        else:
            has_book, available = _check(code, isbn)
        where.append({"kind": "main", "lib_code": code, "lib_name": names.get(code) or event.payload.get("lib_name"),
                      "has_book": has_book, "loan_available": available})
        if available:
            break  # 빌릴 곳을 찾으면 나머지 도서관은 조회하지 않음 (호출량 절약)

    if any(w["loan_available"] for w in where):
        return where
    point = profile.get("home_point")
    if point:
        try:
            radius = profile.get("nearby_radius_km", 3)
            found = nearby.find_nearby_available(isbn, point["lat"], point["lon"], radius)
            known = {w["lib_code"] for w in where}
            for lib in [x for x in found["holding"] if x["lib_code"] not in known][:NEARBY_LIMIT]:
                where.append({"kind": "nearby", "lib_code": lib["lib_code"], "lib_name": lib["lib_name"],
                              "has_book": True, "loan_available": lib["loan_available"],
                              "distance_km": lib["distance_km"]})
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
        near = " — 근처 도서관" if best["kind"] == "nearby" else ""
        return "available", f"{name(best)}에서 바로 빌릴 수 있음{near} (전날 기준)", best
    held = [w for w in where if w["has_book"]]
    if held:
        return "on_loan", f"{name(held[0])}에 있지만 지금은 대출 중", held[0]
    if where and all(w["has_book"] is False for w in where):
        return "not_held", "주 이용 도서관과 근처에 소장한 곳이 없음", None
    return "unknown", "소장·대출 여부를 확인하지 못함", None


def build_card(event: Event, reason: str, evidence: list[str], profile: dict) -> dict:
    """알림용 카드. 이벤트 종류에 따라 보여 줄 내용이 다르다."""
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

    where = _where(event, profile)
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
