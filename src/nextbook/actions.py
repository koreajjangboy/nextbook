"""Step 2-5: 외부 행동은 승인 대기로 남긴다 (human-in-the-loop).

에이전트는 외부 행동을 '제안'만 한다. 실행은 사용자가 승인한 뒤 이 모듈이 한다.
1. propose(): 알리는 결정(개입·묶음)에 에이전트가 행동을 제안하면, 실행될 내용(미리보기)을 만들어
   승인 요청(approvals, status=pending)으로 남긴다.
   - 선호 설정의 '승인이 필요한 행동'(approval_required)에 없는 행동만 승인 없이 바로 실행한다.
     기본 설정은 모든 행동이 승인 필요다.
2. approve(): 승인하면 미리보기와 똑같은 내용으로 실행하고 결과를 기록한다.
3. reject(): 거절하면 기록만 남긴다. 범위가 두 가지다.
   - scope="action" (이 행동만 거절): 이 책에 같은 행동을 다시 제안하지 않는다. 책 알림은 계속한다.
   - scope="book" (이 책 관심 없음): 같은 책은 다음부터 사전 필터에서 침묵한다 (rejected_before).

행동 (모두 바깥으로 보내지 않고 결과물을 만드는 데까지만 한다):
- reservation_guide 예약 안내: 어느 도서관에서 어떻게 빌리거나 예약할지 정리한 안내문
- email_draft 메일 알림 (12/22까지 이름은 메일 초안): 사용자 본인에게 보낼 대출 안내 메일 (발송하지 않음)
- kakao_message 카톡 알림: 사용자 본인에게 보낼 짧은 카카오톡 메시지 (카카오 연동 전이라 발송하지 않음)
실행 결과물은 logs/actions/ 아래 마크다운 파일로 저장한다.

실행:
  uv run python -m nextbook.actions list [user_id]     # 대기 중인 승인 요청
  uv run python -m nextbook.actions show <id>          # 실행될 내용 미리보기
  uv run python -m nextbook.actions approve <id>       # 승인하고 실행
  uv run python -m nextbook.actions reject <id> [메모]  # 이 행동만 거절
  uv run python -m nextbook.actions reject <id> [메모] --book  # 이 책 관심 없음
"""

from pathlib import Path

from nextbook import history_store
from nextbook.config import LOG_DIR
from nextbook.events import Event, now_iso
from nextbook.names import short_library_name, with_object_particle

ACTIONS = {"reservation_guide": "예약 안내", "email_draft": "메일 알림", "kakao_message": "카톡 알림"}
OUTPUT_DIR = LOG_DIR / "actions"


def _library_name(lib: dict) -> str:
    return short_library_name(lib.get("lib_name")) or f"도서관 {lib['lib_code']}"


def display_title(label: str, title: str) -> str:
    """행동 이름 옆에 보여 줄 제목: 제목 앞에 같은 행동 이름이 또 있으면 뗀다."""
    return title.removeprefix(f"{label}: ")


def _book_line(card: dict) -> str:
    book = card["book"]
    return f"『{book['title']}』" + (f" ({book['authors']})" if book.get("authors") else "")


def _where_lines(card: dict) -> list[str]:
    lines = []
    for w in card.get("where", []):
        name = _library_name(w)
        if w.get("distance_km") is not None:
            name += f" ({w['distance_km']}km)"
        if w["loan_available"]:
            state = "대출 가능"
        elif w["has_book"]:
            state = "소장, 대출 중"
        elif w["has_book"] is False:
            state = "소장 안 함"
        else:
            state = "확인 못 함"
        lines.append(f"- {name}: {state}")
    return lines


def _library_names(card: dict) -> str:
    """안내할 도서관 이름. 지금 빌릴 수 있는 주 이용 도서관이 여러 곳이면 모두, 아니면 카드의 대표 도서관."""
    names = [_library_name(w) for w in card.get("where") or []
             if w.get("loan_available") and w.get("kind") != "nearby"]
    if card.get("status") == "available" and names:
        return ", ".join(dict.fromkeys(names))
    return _library_name(card["best"])


def _reservation_guide(card: dict) -> dict:
    best = card.get("best")
    status = card.get("status")
    if status == "available" and best:
        how = (f"{_library_names(card)}에 방문해 대출하세요. 대출 가능 여부는 전날 기준이라, "
               "가기 전에 도서관 홈페이지 소장 검색에서 한 번 더 확인하는 것을 권합니다.")
    elif status == "on_loan" and best:
        name = _library_name(best)
        how = f"{name}에서 대출 중입니다. 도서관 홈페이지에서 예약(대출 예약)을 신청하면 반납되는 대로 빌릴 수 있습니다."
    else:
        how = ("주 이용 도서관에서 빌릴 수 있는지 확인하지 못했습니다. 도서관 홈페이지 소장 검색으로 확인하고, "
               "없으면 상호대차나 희망도서 신청을 이용할 수 있습니다.")
    lines = [f"# 예약 안내: {_book_line(card)}", "", f"**상태:** {card['status_text']}", "",
             f"**방법:** {how}", "", f"**추천 이유:** {card['reason']}"]
    where = _where_lines(card)
    if where:
        lines += ["", "**조회한 도서관**", *where]
    return {"title": f"예약 안내: {card['book']['title']}", "content": "\n".join(lines)}


def _email_draft(card: dict) -> dict:
    topic = "반납 기한 안내" if card.get("status") == "due_soon" else "대출 안내"
    subject = f"[다음책] {_book_line(card)} {topic}"
    body = ["안녕하세요, 다음책입니다.", "",
            f"{_book_line(card)} 소식을 알려 드립니다.", "",
            f"- 상태: {card['status_text']}", f"- 추천 이유: {card['reason']}"]
    where = _where_lines(card)
    if where:
        body += ["", "조회한 도서관:", *where]
    body += ["", "이 메일은 초안이며 발송되지 않았습니다."]
    content = "\n".join([f"# 메일 알림", "", f"**받는 사람:** 사용자 본인", "", f"**제목:** {subject}", "",
                         "```", *body, "```"])
    return {"title": subject, "content": content}


def _kakao_message(card: dict) -> dict:
    """카톡은 짧게: 책, 상태, 빌릴 곳."""
    lines = [f"[다음책] {_book_line(card)}", card["status_text"]]
    best = card.get("best")
    if best and card.get("status") in ("available", "on_loan"):
        lines.append(f"도서관: {_library_names(card)}")
    lines.append(card["reason"])
    content = "\n".join(["# 카톡 알림", "", "**받는 사람:** 사용자 본인 (나에게 보내기)", "",
                         "```", *lines, "```", "", "카카오톡 연동 전이라 실제로 보내지는 않습니다."])
    return {"title": f"카톡 알림: {card['book']['title']}", "content": content}


def prepare(action: str, card: dict) -> dict:
    """실행될 내용을 미리 만든다. 승인 화면에 그대로 보여 주고, 승인하면 이 내용 그대로 실행한다."""
    if action == "reservation_guide":
        return _reservation_guide(card)
    if action == "email_draft":
        return _email_draft(card)
    if action == "kakao_message":
        return _kakao_message(card)
    raise ValueError(f"모르는 행동: {action}")


def propose(event: Event, action: str, card: dict, profile: dict, decision_id: int,
            rationale: str) -> dict:
    """행동 제안을 승인 요청으로 남긴다. 승인이 필요 없게 설정된 행동이면 바로 실행한다.
    사용자가 이 책에 대해 같은 행동을 거절한 적이 있으면 요청을 만들지 않는다 (status=skipped)."""
    if action not in ACTIONS:
        raise ValueError(f"모르는 행동: {action}")
    if event.isbn13 and history_store.was_rejected(event.user_id, event.isbn13, action):
        return {"approval_id": None, "status": "skipped",
                "reason": f"이 책의 {with_object_particle(ACTIONS[action])} 전에 거절함"}
    preview = prepare(action, card)
    required = action in profile.get("approval_required", list(ACTIONS))
    approval_id = history_store.request_approval(
        event.user_id, action, isbn13=event.isbn13, decision_id=decision_id,
        payload={"label": ACTIONS[action], "rationale": rationale, "preview": preview,
                 "event_id": event.event_id, "approval_required": required},
    )
    if required:
        return {"approval_id": approval_id, "status": "pending"}
    history_store.decide_approval(approval_id, approved=True, note="승인이 필요 없는 행동으로 설정되어 자동 실행")
    result = execute(approval_id)
    return {"approval_id": approval_id, "status": "approved", "result": result}


def execute(approval_id: int) -> dict:
    """승인된 요청을 실행한다: 미리보기 내용을 결과물 파일로 저장한다 (바깥으로 보내지 않음)."""
    row = history_store.get_approval(approval_id)
    if row is None or row["status"] != "approved":
        raise ValueError(f"승인된 요청이 아님: {approval_id}")
    if row["payload"].get("result"):
        return row["payload"]["result"]  # 이미 실행함
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"{approval_id}_{row['action']}.md"
    path.write_text(row["payload"]["preview"]["content"] + "\n", encoding="utf-8")
    result = {"executed_at": now_iso(), "output": str(path.relative_to(LOG_DIR.parent))
              if path.is_relative_to(LOG_DIR.parent) else str(path)}
    history_store.record_action_result(approval_id, result)
    return result


def approve(approval_id: int, note: str | None = None) -> dict:
    history_store.decide_approval(approval_id, approved=True, note=note)
    return execute(approval_id)


def reject(approval_id: int, note: str | None = None, scope: str = "action") -> dict:
    """거절을 기록한다.
    scope="action": 이 책에 같은 행동을 다시 제안하지 않음 / scope="book": 같은 책을 다시 알리지 않음."""
    return history_store.decide_approval(approval_id, approved=False, note=note, reject_scope=scope)


def main() -> None:
    import argparse
    import sys

    sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="외부 행동 승인 요청 관리")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").add_argument("user_id", nargs="?", default="sample")
    sub.add_parser("show").add_argument("id", type=int)
    sub.add_parser("approve").add_argument("id", type=int)
    r = sub.add_parser("reject")
    r.add_argument("id", type=int)
    r.add_argument("note", nargs="?")
    r.add_argument("--book", action="store_true", help="이 책 관심 없음 (같은 책을 다시 알리지 않음)")
    args = parser.parse_args()

    if args.cmd == "list":
        rows = history_store.pending_approvals(args.user_id)
        print(f"대기 중인 승인 요청 {len(rows)}건")
        for row in rows:
            print(f"  #{row['id']} {row['payload'].get('label')}: "
                  f"{display_title(row['payload'].get('label') or '', row['payload']['preview']['title'])}")
    elif args.cmd == "show":
        row = history_store.get_approval(args.id)
        if row is None:
            sys.exit(f"없는 요청: {args.id}")
        print(f"#{row['id']} {row['payload'].get('label')} [{row['status']}]")
        print(f"제안 이유: {row['payload'].get('rationale')}\n")
        print(row["payload"]["preview"]["content"])
    elif args.cmd == "approve":
        result = approve(args.id)
        print(f"승인하고 실행함: {result['output']}")
    elif args.cmd == "reject":
        if args.book:
            reject(args.id, args.note, scope="book")
            print("이 책 관심 없음으로 거절함. 같은 책은 다음부터 알리지 않습니다.")
        else:
            reject(args.id, args.note)
            print("이 행동만 거절함. 이 책에 같은 행동을 다시 제안하지 않습니다 (책 알림은 계속).")


if __name__ == "__main__":
    main()
