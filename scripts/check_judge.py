"""Step 2-3 확인: 에이전트 판단이 정해진 형식으로 나오고, 알림 강도에 따라 개입/묶음이 나뉘며,
근거·확인한 사실·호출한 도구·LangSmith 실행 id가 판단 기록에 남는지 검사한다.

임시 DB 스키마에서만 쓰고 끝나면 지운다. LLM 대신 정해진 답을 내는 가짜 모델을 쓴다. 정보나루는 부르지 않는다.
실행: uv run python scripts/check_judge.py
"""

import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA
os.environ["LANGSMITH_TRACING"] = "false"  # 가짜 모델 실행은 추적에 남기지 않음

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from nextbook import db, history_store as hs, judge, prefilter, profile_store as ps, replay  # noqa: E402

READ = "9780000000301"
_seq = iter(range(1000))


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def fake_agent(decision: str, urgent: bool, reason: str):
    """프로필을 조회한 뒤 Judgment 형식으로 답하는 에이전트."""
    msgs = iter([
        AIMessage(content="", tool_calls=[{"name": "get_user_profile", "args": {"user_id": "sample"},
                                           "id": f"c{next(_seq)}"}]),
        AIMessage(content="", tool_calls=[{"name": "Judgment", "id": f"c{next(_seq)}", "args": {
            "decision": decision, "urgent": urgent, "reason": reason,
            "evidence": ["선호 주제 KDC 0에 해당", "관심 키워드 '데이터'와 일치"]}}]),
    ])
    return judge.build_judge_agent(model=FakeToolModel(messages=msgs))


def event(event_type: str, isbn: str) -> dict:
    payload = {"lib_code": "111", "book": {"isbn13": isbn, "bookname": f"책{isbn[-3:]}"}}
    if event_type == "wishlist_available":
        payload["loan_available"] = True
    return {"event_id": f"j{next(_seq)}", "user_id": "sample", "type": event_type,
            "occurred_at": "2026-12-15T09:00:00+09:00", "source": "replay", "payload": payload}


def run(raw: dict, decision: str, urgent: bool = False) -> judge.Outcome:
    from nextbook.events import validate
    return judge.judge(validate(raw), fake_agent(decision, urgent, f"{decision} 테스트 이유"))


def set_level(level: str) -> None:
    ps.save_profile({**ps.load_profile("sample"), "alert_level": level})


def main() -> None:
    db.migrate()
    ps.save_profile({**ps.load_profile("sample"), "read_books": [{"isbn13": READ, "title": "읽은 책"}]})

    # 1. 최종 결정 규칙 (코드만)
    J = judge.Judgment
    cases = [
        (J(decision="act", urgent=False, reason="r", evidence=[]), "normal", "digest"),
        (J(decision="act", urgent=False, reason="r", evidence=[]), "quiet", "digest"),
        (J(decision="act", urgent=False, reason="r", evidence=[]), "active", "act"),
        (J(decision="act", urgent=True, reason="r", evidence=[]), "quiet", "act"),
        (J(decision="hold", urgent=True, reason="r", evidence=[]), "active", "hold"),
        (J(decision="silent", urgent=False, reason="r", evidence=[]), "active", "silent"),
    ]
    for j, level, expected in cases:
        assert judge.final_decision("new_arrival", j, level) == expected, (j, level, expected)
    # 반납 기한은 모델이 급하지 않다고 해도 묶음으로 미루지 않는다. 알리지 않기로 한 판단은 그대로
    for decision, expected in (("act", "act"), ("hold", "hold"), ("silent", "silent")):
        j = J(decision=decision, urgent=False, reason="r", evidence=[])
        for level in ("quiet", "normal"):
            assert judge.final_decision("due_soon", j, level) == expected, (decision, level)
    print(f"최종 결정 규칙 OK ({len(cases)}건: 급하지 않은 추천은 '적극'일 때만 바로 알림, 반납 기한은 항상 바로 알림)")

    # 2. 에이전트 판단 → 기록
    set_level("normal")
    o = run(event("new_arrival", "9780000000310"), "act", urgent=False)
    assert o.decision == "digest" and o.judgment.decision == "act"
    o = run(event("wishlist_available", "9780000000311"), "act", urgent=True)
    assert o.decision == "act"
    o_hold = run(event("new_arrival", "9780000000312"), "hold")
    o_silent = run(event("new_arrival", "9780000000313"), "silent")
    assert (o_hold.decision, o_silent.decision) == ("hold", "silent")
    set_level("active")
    assert run(event("new_arrival", "9780000000314"), "act").decision == "act"
    set_level("normal")
    print("에이전트 판단 OK (묶음, 개입, 보류, 침묵, '적극'이면 바로 개입)")

    rows = {r["id"]: r for r in hs.recent_decisions("sample")}
    rec = rows[o_hold.decision_id]
    d = rec["detail"]
    assert rec["reason"] == "hold 테스트 이유" and rec["isbn13"] == "9780000000312"
    assert d["stage"] == "agent" and d["agent_decision"] == "hold"
    assert d["tools_called"] == ["get_user_profile"], d["tools_called"]
    assert len(d["evidence"]) == 2 and d["langsmith_run_id"] == o_hold.run_id
    assert d["checked_availability"] == {"main": {}, "nearby": None}, d  # 대출 조회 도구를 안 불렀음
    # U-3: 카드와 이유 문장이 같은 조회 결과에서 나오도록 프롬프트가 조회 순서·감지기 사실·같은 결과 사용을 안내
    for rule in ("우선순위 순서대로", "주 이용 도서관 어디에서도 빌릴 수 없을 때만 find_nearby_available",
                 "payload loan_available은 감지기가 방금 확인한 사실", "알림 카드도 같은 조회 결과로",
                 # 12/18 결정: 관련 있지만 지금 못 빌리는 책은 예약 안내 개입, 보류는 근거가 약할 때만
                 "대출 중이라는 이유로 hold하지 않습니다", "지금 빌릴 수 있는지는 hold의 이유가 아닙니다",
                 # 12/21: 관심과 일부만 겹치는 책은 hold, silent는 이어지는 부분이 전혀 없을 때만 (실행 기록 02)
                 "활용 사례·소재·배경으로만 나오는 책", "act도 silent도 아니라 hold",
                 "이어지는 부분이 전혀 없거나", "silent가 아니라 hold"):
        assert rule in judge.JUDGE_PROMPT, rule
    print("판단 기록 OK (근거, 확인한 사실, 호출한 도구, 확인한 대출 사실, 알림 강도, LangSmith 실행 id)")

    # 3. 처리 흐름: 사전 필터에 걸린 이벤트는 에이전트를 부르지 않음
    calls: list[str] = []
    agent = fake_agent("act", False, "흐름 테스트")
    base = judge.make_handler(agent)

    def counting(e):
        calls.append(e.event_id)
        return base(e)

    events = [event("new_arrival", READ), event("new_arrival", "9780000000320")]
    report = replay.process(events, prefilter.make_handler(counting))
    assert len(report.handled) == 2 and calls == [events[1]["event_id"]], (report, calls)
    print("처리 흐름 OK (읽은 책은 사전 필터에서 침묵, 새 책만 에이전트 판단 → 묶음)")

    # 묶음은 알린 것으로 세어 다음 신착 알림을 막는다 (반복 한도)
    assert hs.notification_count("sample", "9780000000320") == 1

    # 4. 모델이 판단 결과 없이 끝나면 한 번 더 묻고, 그래도 없으면 JudgeError (12/18 실제 모델에서 한 번 있었음)
    class Flaky:
        def __init__(self, inner, misses):
            self.inner, self.misses, self.calls = inner, misses, 0

        def invoke(self, payload, config=None):
            self.calls += 1
            if self.calls <= self.misses:
                return {"messages": [], "structured_response": None}
            return self.inner.invoke(payload, config=config)

    once = Flaky(fake_agent("act", False, "다시 물어 받은 판단"), misses=1)
    from nextbook.events import validate
    o = judge.judge(validate(event("new_arrival", "9780000000339")), once)
    assert once.calls == 2 and o.judgment.decision == "act" and o.judgment.reason == "다시 물어 받은 판단", o
    never = Flaky(fake_agent("act", False, "x"), misses=judge.JUDGE_ATTEMPTS)
    raw = event("new_arrival", "9780000000347")
    try:
        replay.process([raw], judge.make_handler(never))
        raise AssertionError("JudgeError가 나야 함")
    except judge.JudgeError:
        pass
    assert never.calls == judge.JUDGE_ATTEMPTS
    assert not hs.is_event_processed("sample", raw["event_id"]), "판단 못 한 이벤트는 다음에 다시 처리"
    print(f"판단 결과 없음 OK (한 번 더 물어 판단, {judge.JUDGE_ATTEMPTS}번 모두 없으면 JudgeError·처리 완료 표시 안 함)")


if __name__ == "__main__":
    try:
        main()
        print("모두 통과")
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
