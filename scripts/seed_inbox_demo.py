"""알림함 화면을 브라우저에서 보기 위한 예시 판단 기록을 실제 DB에 넣는다 (LLM·정보나루 호출 없음).

- 사용자 'inbox_demo'를 demo.json과 같은 설정으로 만들고, data/events/demo_basic.json 7건을
  사전 필터 → 가짜 모델(GenericFakeChatModel) 판단 순으로 처리한다. 판단은 시나리오의 expected대로.
- 소장·대출 여부와 근처 도서관은 가짜 값이다. '근처에서 빌리기'가 보이도록 경제 신착 1권은
  주 이용 도서관에서 대출 중으로 두고, 근처 도서관은 '(가상)'이 붙은 이름으로 넣는다.
- 실행할 때마다 inbox_demo의 기록을 지우고 새로 만든다. demo 사용자의 기록은 건드리지 않는다.

실행: uv run python scripts/seed_inbox_demo.py          # 넣기 (다시 실행하면 새로 만듦)
      uv run python scripts/seed_inbox_demo.py --clear  # inbox_demo 사용자와 기록 지우기
화면: uv run streamlit run app/streamlit_app.py → 알림함 → 사이드바 사용자 ID에 inbox_demo
"""

import json
import os
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(errors="replace")
os.environ["LANGSMITH_TRACING"] = "false"  # 가짜 판단은 LangSmith에 남기지 않음

import requests  # noqa: E402
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from nextbook import db, judge, library_api, nearby, prefilter, profile_store as ps, replay  # noqa: E402
from nextbook.config import PROFILE_DIR  # noqa: E402

USER = "inbox_demo"
SCENARIO = ROOT / "data" / "events" / "demo_basic.json"
GURO, SEOUL, NURI = "111009", "111314", "111525"
ECON, POPULAR = "9791193482155", "9791164848652"

# 가짜 소장·대출 여부: (도서관, 책) → (소장, 대출 가능). 없으면 미소장
HOLDINGS = {
    (NURI, ECON): (True, False), (GURO, ECON): (True, False),  # 주 이용 도서관에서 대출 중
    (GURO, POPULAR): (True, True),
}
FAKE_NEARBY = [  # 경제 신착의 근처 도서관 (가상)
    {"lib_code": "X1", "lib_name": "(가상) 근처 도서관 가", "distance_km": 0.9, "loan_available": True},
    {"lib_code": "X2", "lib_name": "(가상) 근처 도서관 나", "distance_km": 2.4, "loan_available": True},
    {"lib_code": "X3", "lib_name": "(가상) 근처 도서관 다", "distance_km": 0.6, "loan_available": False},
]

# 이벤트별 가짜 판단 (decision, urgent, reason, evidence). 사전 필터에서 끝나는 이벤트(읽은 책)는 없음
JUDGMENTS = {
    "new_arrival:111525:9791193482155": (
        "act", False, "관심 주제(3 사회과학)의 경제 책이라 이번 주 묶음에 넣었습니다.",
        ["주제분류 322.01 경제정책 → 관심 주제 3 사회과학", "급하지 않은 신착 추천", "알림 강도 보통"]),
    "new_arrival:111525:9791171174461": (
        "silent", False, "아동 대상 소설이라 선호 주제와 맞지 않습니다.",
        ["ISBN 부가기호 7(아동)", "주제분류 813 한국 소설 → 관심 주제 아님"]),
    "wishlist_available:111009:9788994405216": (
        "act", True, "찜한 책 『UML 분석 설계 실무』를 구로도서관에서 지금 빌릴 수 있습니다.",
        ["찜한 책 목록에 있음", "감지기 확인: 구로도서관 대출 가능(전날 기준)"]),
    "due_soon:111314:9791124137307:D-3": (
        "act", True, "서울도서관에서 빌린 책의 반납일이 3일 남았습니다.",
        ["대출 중인 책 목록에 있음", "반납일 2026-12-24 (D-3)"]),
    "popularity_change:9791164848652:2026-12": (
        "act", False, "관심 주제(3 사회과학)의 경제 책이 인기 순위 37위에서 4위로 올랐습니다.",
        ["주제분류 329.431 재정 → 관심 주제 3 사회과학", "인기 순위 37위 → 4위 (가상 순위)"]),
    "finished_reading:9788962627015": (
        "silent", False, "다 읽은 책이 관심 주제·관심 키워드로 이어지지 않아 따로 알리지 않습니다.",
        ["주제분류 404 자연과학 수필 → 관심 주제(KDC 3·5) 아님", "관심 키워드 '인공지능'·'데이터'와 무관"]),
}


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def no_http(url, *args, **kwargs):
    raise AssertionError(f"외부 호출 금지: {url}")


def fake_exists(lib_code, isbn13):
    has, avail = HOLDINGS.get((lib_code, isbn13), (False, False))
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": has, "loan_available": avail}


def fake_detail(isbn13):
    raise library_api.LibraryAPIError("예시 데이터: 도서 상세는 이벤트 정보만 씀")


def fake_nearby(isbn13, lat, lon, radius):
    return {"isbn13": isbn13, "holding": [dict(x) for x in FAKE_NEARBY] if isbn13 == ECON else []}


def fake_judge(event):
    decision, urgent, reason, evidence = JUDGMENTS[event.event_id]
    model = FakeToolModel(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "get_user_profile", "args": {"user_id": USER}, "id": "t1"}]),
        AIMessage(content="", tool_calls=[{"name": "Judgment", "id": "j1", "args": {
            "decision": decision, "urgent": urgent, "reason": reason, "evidence": evidence}}]),
    ]))
    outcome = judge.judge(event, judge.build_judge_agent(model=model))
    print(f"  [{event.type}] {judge.LABELS[outcome.decision]}: {reason}")
    return outcome


def clear() -> None:
    with db.connect() as conn:  # decisions·approvals·processed_events는 ON DELETE CASCADE로 함께 지워짐
        conn.execute("DELETE FROM profiles WHERE user_id = %s", (USER,))


def seed() -> None:
    clear()
    profile = json.loads((PROFILE_DIR / "demo.json").read_text(encoding="utf-8"))
    ps.save_profile({**profile, "user_id": USER})
    events = [{**e, "user_id": USER} for e in replay.load_scenario(SCENARIO)]
    with mock.patch.object(library_api, "book_exists", fake_exists), \
         mock.patch.object(library_api, "book_detail", fake_detail), \
         mock.patch.object(nearby, "find_nearby_available", fake_nearby), \
         mock.patch.object(judge, "LLM_MODEL", "fake (scripts/seed_inbox_demo.py)"), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        report = replay.process(events, prefilter.make_handler(fake_judge))
    print(report.summary())


def main() -> None:
    db.migrate()
    if "--clear" in sys.argv:
        clear()
        print(f"'{USER}' 사용자와 판단 기록을 지웠습니다.")
        return
    print(f"'{USER}' 예시 판단 기록 만들기 (가짜 판단, 외부 호출 없음)")
    seed()
    print("화면: uv run streamlit run app/streamlit_app.py → 알림함 → 사이드바 사용자 ID에 inbox_demo")


if __name__ == "__main__":
    main()
