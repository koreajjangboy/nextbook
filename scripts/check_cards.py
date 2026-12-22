"""Step 2-4 확인: 추천 카드가 도서관·대출 가능 여부·추천 이유를 담고,
주 이용 도서관에서 못 빌리면 근처 도서관을 찾으며, 이번 주 묶음이 도서관별로 정리되는지 검사한다.

임시 DB 스키마에서만 쓰고 끝나면 지운다. 정보나루 응답과 LLM은 가짜로 대체한다.
실행: uv run python scripts/check_cards.py
"""

import os
import sys
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA
os.environ["LANGSMITH_TRACING"] = "false"

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from nextbook import actions, cards, db, history_store as hs, judge, library_api, nearby, profile_store as ps  # noqa: E402
from nextbook.events import validate  # noqa: E402

MAIN_A, MAIN_B, NEAR = "111", "222", "333"
AVAIL_A, ONLY_B, NEARBY_ONLY, NOWHERE, BROKEN, B_AND_NEAR = (f"97800000004{i:02d}" for i in range(6))

# 도서관별 (소장, 대출 가능)
HOLDINGS = {
    (MAIN_A, AVAIL_A): (True, True),
    (MAIN_A, ONLY_B): (False, False), (MAIN_B, ONLY_B): (True, True),
    (MAIN_A, NEARBY_ONLY): (True, False), (MAIN_B, NEARBY_ONLY): (False, False),
    (MAIN_A, NOWHERE): (False, False), (MAIN_B, NOWHERE): (False, False),
    # 12/17 실제 모델 사례: 첫 주 이용 도서관엔 없고, 두 번째 주 이용 도서관과 근처 도서관 둘 다 대출 가능
    (MAIN_A, B_AND_NEAR): (False, False), (MAIN_B, B_AND_NEAR): (True, True),
}
EXISTS_CALLS: list[tuple[str, str]] = []


def fake_exists(lib_code, isbn13):
    EXISTS_CALLS.append((lib_code, isbn13))
    if isbn13 == BROKEN:
        raise library_api.LibraryAPIError("키 없음")
    has, avail = HOLDINGS[(lib_code, isbn13)]
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": has, "loan_available": avail}


def fake_detail(isbn13):
    return {"bookname": "상세 제목", "authors": "홍길동", "publisher": "출판사", "class_no": "004"}


def fake_nearby(isbn13, lat, lon, radius):
    holding = [{"lib_code": NEAR, "lib_name": "근처도서관", "distance_km": 1.2, "loan_available": True}]
    return {"holding": holding if isbn13 in (NEARBY_ONLY, B_AND_NEAR) else []}


_seq = iter(range(1000))


def event(event_type, isbn, lib=MAIN_A, **extra):
    payload = {"lib_code": lib, "book": {"isbn13": isbn, "bookname": f"책{isbn[-2:]}"}} | extra
    if event_type == "popularity_change":
        payload = {"rank": 4, "previous_rank": 37, "basis": "가상 순위"} | payload
    return validate({"event_id": f"c{next(_seq)}", "user_id": "sample", "type": event_type,
                     "occurred_at": "2026-12-15T09:00:00+09:00", "source": "replay", "payload": payload})


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def fake_agent(decision, urgent, tool_calls=(), reason="관심 키워드 '데이터'와 맞음"):
    """tool_calls: 판단 전에 부를 도구 [(이름, 인자), ...]. 한 번에 하나씩 부른다."""
    steps = [AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"t{next(_seq)}"}])
             for name, args in tool_calls]
    return judge.build_judge_agent(model=FakeToolModel(messages=iter(steps + [
        AIMessage(content="", tool_calls=[{"name": "Judgment", "id": f"j{next(_seq)}", "args": {
            "decision": decision, "urgent": urgent, "reason": reason,
            "evidence": ["관심 키워드 '데이터'"]}}]),
    ])))


def check(lib, isbn):
    return ("check_book_availability", {"lib_code": lib, "isbn13": isbn})


def near(isbn):
    return ("find_nearby_available", {"isbn13": isbn, "user_id": "sample"})


def main() -> None:
    db.migrate()
    profile = {**ps.load_profile("sample"),
               "libraries": [{"lib_code": MAIN_A, "lib_name": "가도서관", "priority": 1},
                             {"lib_code": MAIN_B, "lib_name": "나도서관", "priority": 2}],
               "home_point": {"lat": 37.5, "lon": 127.0}, "nearby_radius_km": 3,
               "loans": [{"isbn13": AVAIL_A, "title": "대출 중", "due_date": "2026-12-18"}]}
    ps.save_profile(profile)
    profile = ps.load_profile("sample")

    with mock.patch.object(library_api, "book_exists", fake_exists), \
         mock.patch.object(library_api, "book_detail", fake_detail), \
         mock.patch.object(nearby, "find_nearby_available", fake_nearby):

        def card(ev):
            return cards.build_card(ev, "이유", ["사실"], profile)

        c = card(event("new_arrival", AVAIL_A))
        assert c["status"] == "available" and c["best"]["lib_name"] == "가도서관", c
        assert c["book"]["authors"] == "홍길동" and c["book"]["title"] == "책00"  # 빠진 항목만 상세로 채움
        assert "가도서관에서 바로 빌릴 수 있음" in c["status_text"]

        c = card(event("new_arrival", ONLY_B))
        assert c["status"] == "available" and c["best"]["lib_code"] == MAIN_B
        assert [w["lib_code"] for w in c["where"]] == [MAIN_A, MAIN_B]

        c = card(event("new_arrival", NEARBY_ONLY))
        assert c["status"] == "available" and c["best"]["kind"] == "nearby"
        assert "근처도서관(1.2km)" in c["status_text"] and "근처 도서관" in c["status_text"]

        c = card(event("new_arrival", NOWHERE))
        assert c["status"] == "not_held", c

        c = card(event("new_arrival", BROKEN))
        assert c["status"] == "unknown" and c["status_text"] == "소장·대출 여부를 확인하지 못함"

        c = card(event("wishlist_available", BROKEN, loan_available=True))
        assert c["status"] == "available"  # 감지기가 확인한 상태를 그대로 씀 (다시 조회하지 않음)

        c = card(event("due_soon", AVAIL_A, due_date="2026-12-18", days_left=3))
        assert c["status"] == "due_soon" and c["status_text"] == "반납일 2026-12-18 (D-3)" and c["where"] == []
        print("카드 OK (주 이용 도서관 → 다른 주 이용 도서관 → 근처 도서관, 미소장, 조회 실패, 찜한 책, 반납 기한)")

        # 판단과 연결: 알리는 결정에만 카드가 붙는다
        o = judge.judge(event("new_arrival", AVAIL_A), fake_agent("act", False))
        assert o.decision == "digest" and o.card and o.card["reason"] == "관심 키워드 '데이터'와 맞음"
        o2 = judge.judge(event("new_arrival", ONLY_B), fake_agent("act", False))
        o3 = judge.judge(event("new_arrival", NEARBY_ONLY), fake_agent("act", False))
        o4 = judge.judge(event("new_arrival", NOWHERE), fake_agent("act", False))
        oh = judge.judge(event("new_arrival", BROKEN), fake_agent("hold", False))
        assert oh.card is None
        rows = {r["id"]: r for r in hs.recent_decisions("sample")}
        assert rows[o.decision_id]["detail"]["card"]["status"] == "available"
        assert "card" not in rows[oh.decision_id]["detail"]
        print("판단 연결 OK (개입·묶음에만 카드, 보류·침묵은 카드 없음, 카드는 판단 기록에 저장)")

        # U-3: 카드 도서관 = 에이전트가 확인한 사실의 도서관 (급한 개입이라 이번 주 묶음 수에는 들어가지 않음)
        def agent_checked_lib(o):
            facts = hs.recent_decisions("sample", limit=1)[0]["detail"]["checked_availability"]
            libs = {c for c, v in facts["main"].items() if v["loan_available"]}
            return libs | {x["lib_code"] for x in facts["nearby"] or [] if x["loan_available"]}

        # ① 12/17 사례: 에이전트는 주 이용 A(미소장) → 근처 도서관. 코드 순서라면 주 이용 B를 골랐을 것
        EXISTS_CALLS.clear()
        o = judge.judge(event("popularity_change", B_AND_NEAR),
                        fake_agent("act", True, [check(MAIN_A, B_AND_NEAR), near(B_AND_NEAR)],
                                   reason="주 이용 가도서관엔 없지만 근처도서관(1.2km)에서 대출 가능"))
        assert o.card["best"]["lib_code"] == NEAR and o.card["best"]["source"] == "agent", o.card
        assert agent_checked_lib(o) == {NEAR} and "근처도서관" in o.card["status_text"]
        assert (MAIN_B, B_AND_NEAR) not in EXISTS_CALLS, EXISTS_CALLS  # 카드가 따로 다른 도서관을 찾지 않음
        assert [w["lib_code"] for w in o.card["where"]] == [MAIN_A, NEAR]

        # ② 에이전트가 주 이용 A·B를 순서대로 확인 → 카드도 B, 다시 조회하지 않음
        EXISTS_CALLS.clear()
        o = judge.judge(event("popularity_change", B_AND_NEAR),
                        fake_agent("act", True, [check(MAIN_A, B_AND_NEAR), check(MAIN_B, B_AND_NEAR)]))
        assert o.card["best"]["lib_code"] == MAIN_B and agent_checked_lib(o) == {MAIN_B}
        assert EXISTS_CALLS == [(MAIN_A, B_AND_NEAR), (MAIN_B, B_AND_NEAR)], EXISTS_CALLS  # 에이전트 호출 2번뿐

        # ③ 에이전트 조회가 실패하면 확인한 사실이 아님 → 찜한 책은 감지기 상태 그대로 (대출 가능)
        o = judge.judge(event("wishlist_available", BROKEN, loan_available=True),
                        fake_agent("act", True, [check(MAIN_A, BROKEN)]))
        facts = hs.recent_decisions("sample", limit=1)[0]["detail"]["checked_availability"]
        assert facts == {"main": {}, "nearby": None}, facts
        assert o.card["status"] == "available" and o.card["best"]["source"] == "detector"

        # ③-2 찜한 책을 두 도서관에서 빌릴 수 있으면 한 카드에 모두 (다시 조회하지 않음, 카톡 내용에도 모두)
        both = [{"lib_code": MAIN_A, "lib_name": "가도서관"}, {"lib_code": MAIN_B, "lib_name": "나도서관"}]
        for steps in ([], [check(MAIN_A, AVAIL_A)]):  # 에이전트가 다시 조회하지 않아도, 한 곳만 조회해도
            EXISTS_CALLS.clear()
            o = judge.judge(event("wishlist_available", AVAIL_A, loan_available=True, available_libraries=both),
                            fake_agent("act", True, steps))
            assert [w["lib_code"] for w in o.card["where"] if w["loan_available"]] == [MAIN_A, MAIN_B], o.card
            assert o.card["status_text"].startswith("가도서관 · 나도서관에서 바로"), o.card["status_text"]
            assert len(EXISTS_CALLS) == len(steps), EXISTS_CALLS
            assert "도서관: 가도서관, 나도서관" in actions.prepare("kakao_message", o.card)["content"]

        # ④ 에이전트가 빌릴 곳을 못 찾았으면 코드가 이어서 찾되, 에이전트가 확인한 도서관은 다시 조회하지 않음
        EXISTS_CALLS.clear()
        o = judge.judge(event("popularity_change", NOWHERE), fake_agent("act", True, [check(MAIN_A, NOWHERE)]))
        assert o.card["status"] == "not_held"
        assert EXISTS_CALLS == [(MAIN_A, NOWHERE), (MAIN_B, NOWHERE)], EXISTS_CALLS
        assert [w["source"] for w in o.card["where"]] == ["agent", "code"]
        print("카드 도서관 = 에이전트가 확인한 도서관 OK (근처 우선 사례, 주 이용 2곳, 조회 실패·찜한 책, 이어서 찾기)")

    digest = cards.weekly_digest("sample")
    assert digest["count"] == 4, digest["count"]
    libs = [g["lib_name"] for g in digest["groups"]]
    assert libs[-1] is None and set(libs[:-1]) == {"가도서관", "나도서관", "근처도서관"}, libs
    assert "이번 주 가도서관에서 빌릴 책 1권" in digest["summary"]
    assert "지금은 빌릴 수 없는 책(대출 중·미소장·확인 못 함) 1권" in digest["summary"]
    print("이번 주 묶음 OK (도서관별로 묶고, 빌릴 수 없는 책은 맨 뒤)")
    print(digest["summary"])


if __name__ == "__main__":
    try:
        main()
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
