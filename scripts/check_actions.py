"""Step 2-5 확인: 외부 행동은 제안만 되고 승인 대기로 남으며, 승인하면 미리보기 그대로 실행되고,
거절하면 같은 책을 다시 알리지 않는지 검사한다.

임시 DB 스키마와 임시 폴더에서만 쓰고 끝나면 지운다. 정보나루 응답과 LLM은 가짜로 대체한다.
실행: uv run python scripts/check_actions.py
"""

import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA
os.environ["LANGSMITH_TRACING"] = "false"

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from nextbook import actions, db, history_store as hs, judge, library_api, prefilter  # noqa: E402
from nextbook import profile_store as ps, replay  # noqa: E402
from nextbook.events import validate  # noqa: E402

LIB = "111"
WISH, LOAN, PLAIN, AUTO = (f"97800000005{i:02d}" for i in range(4))
OUT = Path(tempfile.mkdtemp(prefix="nextbook_actions_"))
_seq = iter(range(1000))


def fake_exists(lib_code, isbn13):
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": True, "loan_available": isbn13 != LOAN}


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def fake_agent(decision="act", urgent=True, action="none"):
    return judge.build_judge_agent(model=FakeToolModel(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "Judgment", "id": f"j{next(_seq)}", "args": {
            "decision": decision, "urgent": urgent, "reason": "찜한 책이 대출 가능해짐",
            "evidence": ["찜한 책에 있음"], "proposed_action": action}}]),
    ])))


def raw_event(event_type, isbn, **extra):
    payload = {"lib_code": LIB, "book": {"isbn13": isbn, "bookname": f"책{isbn[-2:]}", "authors": "저자",
                                         "publisher": "출판", "class_no": "004"}} | extra
    return {"event_id": f"a{next(_seq)}", "user_id": "sample", "type": event_type,
            "occurred_at": "2026-12-15T09:00:00+09:00", "source": "replay", "payload": payload}


def run(raw, **agent_kw):
    return judge.judge(validate(raw), fake_agent(**agent_kw))


def main() -> None:
    db.migrate()
    ps.save_profile({**ps.load_profile("sample"),
                     "libraries": [{"lib_code": LIB, "lib_name": "가도서관", "priority": 1}],
                     "wishlist": [{"isbn13": WISH, "title": "찜"}, {"isbn13": AUTO, "title": "찜2"}]})

    with mock.patch.object(library_api, "book_exists", fake_exists), \
         mock.patch.object(actions, "OUTPUT_DIR", OUT):

        # 1. 제안 → 승인 대기 (실행되지 않음)
        o = run(raw_event("wishlist_available", WISH, loan_available=True), action="reservation_guide")
        assert o.decision == "act" and o.action["status"] == "pending", o.action
        aid = o.action["approval_id"]
        row = hs.get_approval(aid)
        assert row["status"] == "pending" and row["decision_id"] == o.decision_id
        preview = row["payload"]["preview"]
        assert "가도서관" in preview["content"] and "방문해 대출" in preview["content"]
        assert not list(OUT.glob("*")), "승인 전에 실행되면 안 됨"
        assert [r["id"] for r in hs.pending_approvals("sample")] == [aid]
        print("제안 OK (승인 대기로 남고, 승인 전에는 아무것도 실행하지 않음)")

        # 2. 승인 → 미리보기 그대로 실행, 두 번 실행되지 않음
        result = actions.approve(aid)
        out = OUT / f"{aid}_reservation_guide.md"
        assert out.exists() and out.read_text(encoding="utf-8").strip() == preview["content"].strip()
        assert hs.get_approval(aid)["payload"]["result"] == result
        assert actions.execute(aid) == result
        try:
            actions.approve(aid)
            raise AssertionError("이미 결정된 요청을 다시 승인하면 안 됨")
        except ValueError:
            pass
        print("승인 OK (미리보기와 같은 내용으로 실행, 결과 기록, 중복 실행·재승인 막음)")

        # 3. 대출 중인 책 → 예약 신청 안내, 메일 초안
        o = run(raw_event("new_arrival", LOAN), action="reservation_guide")
        assert "예약" in hs.get_approval(o.action["approval_id"])["payload"]["preview"]["content"]
        o = run(raw_event("new_arrival", PLAIN), action="email_draft")
        mail = hs.get_approval(o.action["approval_id"])["payload"]["preview"]
        assert mail["title"].startswith("[다음책]") and "발송되지 않았습니다" in mail["content"]
        assert "사용자 본인\n\n**제목:**" in mail["content"], "받는 사람과 제목은 다른 줄"
        from nextbook import cards
        due = cards.build_card(validate(raw_event("due_soon", LOAN, due_date="2026-12-18", days_left=3)),
                               "반납일이 3일 남음", [], ps.load_profile("sample"))
        assert "반납 기한 안내" in actions.prepare("email_draft", due)["title"]
        kakao = actions.prepare("kakao_message", due)
        assert kakao["title"].startswith("카톡 알림:") and "[다음책]" in kakao["content"]
        assert "보내지는 않습니다" in kakao["content"]
        print("행동 내용 OK (대출 중이면 예약 신청 안내, 메일은 초안만, 카톡은 짧은 메시지만)")

        # 4. 이 행동만 거절 → 책 알림은 계속, 같은 행동은 다시 제안하지 않음, 다른 행동은 제안 가능
        actions.reject(o.action["approval_id"], "메일은 필요 없음")
        assert hs.get_approval(o.action["approval_id"])["payload"]["reject_scope"] == "action"
        v = prefilter.check(validate(raw_event("popularity_change", PLAIN, rank=3, previous_rank=40,
                                               basis="2026-12")), ps.load_profile("sample"))
        assert v is None or v.rule != "rejected_before", v  # 이미 1번 알려서 반복 한도에는 걸림
        before = len(hs.pending_approvals("sample"))
        o = run(raw_event("wishlist_available", WISH, loan_available=True), action="email_draft")
        assert o.action["status"] == "pending", "WISH는 메일 초안을 거절한 적 없음"
        o2 = run(raw_event("popularity_change", PLAIN, rank=3, previous_rank=40, basis="2026-12"),
                 action="email_draft")
        assert o2.decision == "act" and o2.action["status"] == "skipped" and o2.action["approval_id"] is None
        assert len(hs.pending_approvals("sample")) == before + 1, "거절한 행동은 요청을 만들지 않음"
        o3 = run(raw_event("popularity_change", PLAIN, rank=2, previous_rank=40, basis="2026-12"),
                 action="reservation_guide")
        assert o3.action["status"] == "pending", "다른 행동은 제안 가능"
        print("이 행동만 거절 OK (책 알림은 계속, 같은 행동은 요청 안 만듦, 다른 행동은 제안 가능)")

        # 4-1. 이 책 관심 없음 → 같은 책은 사전 필터에서 침묵
        actions.reject(o3.action["approval_id"], "관심 없음", scope="book")
        verdict = prefilter.check(validate(raw_event("new_arrival", PLAIN)), ps.load_profile("sample"))
        assert verdict and verdict.rule == "rejected_before", verdict
        actions.reject(o.action["approval_id"])  # 아래 단계에 영향 없게 정리
        print("이 책 관심 없음 OK (같은 책의 다음 이벤트는 사전 필터에서 침묵)")

        # 5. 보류·침묵이면 제안이 있어도 승인 요청을 만들지 않음
        before = len(hs.pending_approvals("sample"))
        o = run(raw_event("new_arrival", "9780000000590"), decision="hold", action="reservation_guide")
        assert o.action is None and len(hs.pending_approvals("sample")) == before
        print("보류 OK (알리지 않는 결정에는 행동 제안을 만들지 않음)")

        # 6. 승인이 필요 없게 설정한 행동만 바로 실행
        ps.save_profile({**ps.load_profile("sample"), "approval_required": ["email_draft"]})
        o = run(raw_event("wishlist_available", AUTO, loan_available=True), action="reservation_guide")
        assert o.action["status"] == "approved" and (OUT / f"{o.action['approval_id']}_reservation_guide.md").exists()
        assert hs.get_approval(o.action["approval_id"])["note"].startswith("승인이 필요 없는")
        print("설정 OK ('승인이 필요한 행동'에서 뺀 행동만 자동 실행, 기록은 남김)")

        # 7. 처리 흐름 안에서도 같은 동작
        ps.save_profile({**ps.load_profile("sample"), "approval_required": list(actions.ACTIONS)})
        ps.save_profile({**ps.load_profile("sample"),
                         "wishlist": ps.load_profile("sample")["wishlist"] + [{"isbn13": "9780000000599", "title": "x"}]})
        handler = prefilter.make_handler(judge.make_handler(fake_agent(action="email_draft")))
        replay.process([raw_event("wishlist_available", "9780000000599", loan_available=True)], handler)
        assert any(r["isbn13"] == "9780000000599" for r in hs.pending_approvals("sample"))
        print("처리 흐름 OK (재생기 → 사전 필터 → 판단 → 승인 대기)")


if __name__ == "__main__":
    try:
        main()
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        shutil.rmtree(OUT, ignore_errors=True)
