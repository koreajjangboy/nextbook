"""Step 3-4 완료 확인: 설정을 바꾸고 저장하면 다음 판단에 바로 반영되는지 검사한다.

같은 이벤트(data/events/demo_basic.json의 첫 신착: 신대방누리도서관 『자본주의는 계속 살아남을 것인가?』, KDC 322.01)를
선호 설정 화면(AppTest)에서 값을 바꾸고 [저장]을 누를 때마다 처리 흐름(replay.process → 사전 필터 → 에이전트 판단)으로
다시 처리한다. 다시 처리할 때는 재생기 --reset과 같은 replay.reset_scenario()로 이 이벤트의 처리·판단 기록을 지운다.

1. 처음(demo 그대로): 사전 필터 통과 → 에이전트가 get_user_profile로 원래 프로필을 봄 → 묶음 (알림 강도 '보통')
2. 제외 키워드에 '자본주의' 추가 후 저장: 사전 필터 excluded로 침묵, 에이전트를 부르지 않음
3. 제외 키워드를 되돌리고 관심 세부 주제·키워드와 알림 강도('적극')를 바꿔 저장: 사전 필터 통과,
   에이전트가 보는 프로필에 바꾼 값이 들어 있음. 같은 가짜 판단(급하지 않은 act)이 이번에는 바로 개입(act)
4. 제외 세부 주제에 '32' 추가 후 저장: 사전 필터 excluded (KDC 32)로 침묵
앱을 다시 띄우거나 캐시를 지우지 않는다 (사전 필터·판단이 이벤트마다 DB에서 프로필을 새로 읽기 때문).

임시 DB 스키마에서만 쓰고 끝나면 지운다. LLM은 GenericFakeChatModel(정해진 답), 정보나루는 가짜 함수로 대체하고
requests를 막아 외부 호출이 0번인지 확인한다. LangSmith 추적은 끈다.
가짜 모델의 답(급하지 않은 act, 이유 문장)은 설정과 상관없이 늘 같다. 검사하는 것은 모델의 판단이 아니라
사전 필터 결과, 에이전트가 get_user_profile로 받는 프로필, 알림 강도에 따른 최종 결정이다.
실행: uv run python scripts/check_settings_effect.py
"""

import json
import os
import sys
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(errors="replace")

SCHEMA = f"check_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA
os.environ["LANGSMITH_TRACING"] = "false"

import requests  # noqa: E402
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from nextbook import db, history_store as hs, judge, library_api, nearby, prefilter  # noqa: E402
from nextbook import profile_store as ps, replay  # noqa: E402
from nextbook.events import validate  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")
SCENARIO = ROOT / "data" / "events" / "demo_basic.json"
EVENT_ID = "new_arrival:111525:9791193482155"
USER, ISBN, NURI = "demo", "9791193482155", "111525"
http_calls: list[str] = []
_seq = iter(range(1000))


def no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def fake_exists(lib_code, isbn13):
    has = lib_code == NURI and isbn13 == ISBN  # 신착이 들어온 도서관에만 있고 대출 가능
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": has, "loan_available": has}


def fake_detail(isbn13):
    return {"bookname": "자본주의는 계속 살아남을 것인가?", "authors": "울리케 헤르만 지음;강영옥 옮김",
            "publisher": "갈라파고스", "class_no": "322.01", "class_nm": "사회과학 > 경제학 > 경제정책"}


def fake_nearby(isbn13, lat, lon, radius):
    return {"isbn13": isbn13, "holding": []}


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


class RecordingAgent:
    """진짜 판단 에이전트(가짜 모델)를 감싸서 실행 결과 메시지를 남긴다. 에이전트를 부른 횟수도 센다."""

    def __init__(self):
        self.calls: list[dict] = []

    def invoke(self, inputs, config=None):
        # 매번 새 가짜 모델: 프로필을 조회한 뒤 '급하지 않은 act'로 답함 (답은 설정과 상관없이 같음)
        model = FakeToolModel(messages=iter([
            AIMessage(content="", tool_calls=[{"name": "get_user_profile", "args": {"user_id": USER},
                                               "id": f"p{next(_seq)}"}]),
            AIMessage(content="", tool_calls=[{"name": "Judgment", "id": f"j{next(_seq)}", "args": {
                "decision": "act", "urgent": False, "reason": "관심 세부 주제(경제학)와 맞는 신착",
                "evidence": ["KDC 322.01", "신대방누리도서관 신착"]}}]),
        ]))
        result = judge.build_judge_agent(model=model).invoke(inputs, config=config)
        self.calls.append(result)
        return result

    def seen_profile(self) -> dict:
        """마지막 실행에서 get_user_profile 도구가 에이전트에게 돌려준 프로필."""
        msgs = [m for m in self.calls[-1]["messages"]
                if isinstance(m, ToolMessage) and m.name == "get_user_profile"]
        assert len(msgs) == 1, [type(m).__name__ for m in self.calls[-1]["messages"]]
        return json.loads(msgs[0].content)


def scenario_event() -> dict:
    events = replay.load_scenario(SCENARIO)
    return next(e for e in events if e["event_id"] == EVENT_ID)


def run(target) -> AppTest:
    at = target.run()
    assert not at.exception, at.exception
    return at


def _save_page(at: AppTest, values: dict) -> None:
    for key, value in values.items():
        widget = (at.radio(key=key) if key == "s_alert" else
                  at.multiselect(key=key) if isinstance(value, list) else at.text_input(key=key))
        widget.set_value(value)
    run(at)
    run(at.button(key="s_save").click())
    assert not at.error, [e.value for e in at.error]
    assert not at.success, "저장 성공 문구는 보이지 않음"


def save(at: AppTest, **values) -> dict:
    """설정 화면에서 값을 바꾸고 [저장]을 누른다 (화면의 저장 = build_profile → profile_store.save_profile).
    알림 강도(s_alert)는 환경설정 페이지에 있으므로 그 페이지에 가서 저장하고 선호 설정으로 돌아온다."""
    env = {k: v for k, v in values.items() if k == "s_alert"}
    prefs = {k: v for k, v in values.items() if k not in env}
    if prefs:
        _save_page(at, prefs)
    if env:
        run(at.switch_page("preferences_page.py"))
        _save_page(at, env)
        run(at.switch_page("settings_page.py"))
    return ps.load_profile(USER)


def process(raw: dict, agent: RecordingAgent) -> dict:
    """재생기 --reset과 같은 방식으로 이 이벤트만 다시 처리하고, 남은 판단 기록을 돌려준다."""
    replay.reset_scenario([raw])
    report = replay.process([raw], prefilter.make_handler(judge.make_handler(agent)))
    assert report.handled == [EVENT_ID] and not report.rejected and not report.skipped, report
    rows = [r for r in hs.recent_decisions(USER, limit=5) if r["event_id"] == EVENT_ID]
    assert len(rows) == 1, rows
    return rows[0]


def main() -> None:
    db.migrate()
    raw = scenario_event()
    event = validate(raw)
    agent = RecordingAgent()

    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(library_api, "book_exists", fake_exists), \
         mock.patch.object(library_api, "book_detail", fake_detail), \
         mock.patch.object(nearby, "find_nearby_available", fake_nearby), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        at = AppTest.from_file(APP, default_timeout=60)
        run(at)  # 첫 화면은 알림함
        run(at.switch_page("settings_page.py"))  # 선호 설정을 열면 demo 프로필을 불러옴 (임시 스키마에 data/profiles/demo.json이 저장됨)
        assert at.session_state["s_base"]["user_id"] == USER
        print(f"이벤트: {EVENT_ID} ({event.payload['book']['bookname']}, KDC {event.payload['book']['class_no']})")

        # 1. 처음 설정 그대로
        rec = process(raw, agent)
        before = agent.seen_profile()
        assert len(agent.calls) == 1
        assert before["interests"]["dtl_kdc"] == ["00", "31", "32"], before["interests"]
        assert before["interests"]["keywords"] == ["인공지능", "데이터"]
        assert before["exclude"]["keywords"] == ["수험서"] and before["alert_level"] == "normal"
        assert rec["decision"] == "digest" and rec["detail"]["stage"] == "agent", rec
        assert rec["detail"]["alert_level"] == "normal" and rec["detail"]["tools_called"] == ["get_user_profile"]
        print("1. 처음 설정: 사전 필터 통과 → 에이전트가 원래 프로필을 봄 → 묶음 (알림 강도 '보통')")

        # 2. 제외 키워드 추가 → 사전 필터에서 침묵
        saved = save(at, s_ex_kw="수험서, 자본주의")
        assert saved["exclude"]["keywords"] == ["수험서", "자본주의"]
        rec = process(raw, agent)
        assert len(agent.calls) == 1, "제외 조건에 걸린 이벤트는 에이전트를 부르지 않음"
        assert rec["decision"] == "silent" and rec["detail"] == {"stage": "prefilter", "rule": "excluded"}, rec
        assert "제외 키워드 '자본주의'" in rec["reason"], rec["reason"]
        print(f"2. 제외 키워드 '자본주의' 저장 → 사전 필터 excluded로 침묵, 에이전트 호출 없음 ({rec['reason']})")

        # 3. 제외 키워드를 되돌리고 관심 주제·알림 강도를 바꿈 → 에이전트가 바뀐 프로필을 봄
        saved = save(at, s_ex_kw="수험서", s_kdc=["3"], s_keywords="인공지능, 데이터, 자본주의",
                     s_alert="active")
        assert prefilter.check(event, saved) is None, "제외를 되돌리면 다시 통과"
        rec = process(raw, agent)
        after = agent.seen_profile()
        assert len(agent.calls) == 2
        assert after["interests"]["kdc"] == ["3"], after["interests"]
        assert after["interests"]["dtl_kdc"] == ["00", "31", "32"], "관심 세부 주제는 화면에서 뺐으므로 그대로"
        assert after["interests"]["keywords"] == ["인공지능", "데이터", "자본주의"]
        assert after["exclude"]["keywords"] == ["수험서"] and after["alert_level"] == "active"
        assert after == saved, "에이전트가 보는 프로필 = 방금 저장한 프로필"
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        assert changed == ["alert_level", "interests"], changed
        # 가짜 모델의 판단(급하지 않은 act)은 1번과 같지만 알림 강도가 '적극'이라 바로 개입
        assert rec["decision"] == "act" and rec["detail"]["alert_level"] == "active", rec
        assert rec["detail"]["agent_decision"] == "act" and rec["detail"]["urgent"] is False
        print("3. 관심 대주제(5 기술과학 뺌)·키워드('자본주의' 추가)·알림 강도('적극') 저장 → 에이전트가 받은 프로필에 "
              f"바뀐 값이 들어 있음 (바뀐 항목: {', '.join(changed)}), 같은 판단이 묶음 → 바로 개입")

        # 4. 제외할 주제(대주제 한 자리) 추가 → 사전 필터에서 침묵 (분류번호 322.01이 '3'으로 시작)
        saved = save(at, s_ex_kdc=["3"])
        assert saved["exclude"]["dtl_kdc"] == ["3"]
        rec = process(raw, agent)
        assert len(agent.calls) == 2, "제외 조건에 걸린 이벤트는 에이전트를 부르지 않음"
        assert rec["decision"] == "silent" and rec["detail"]["rule"] == "excluded", rec
        assert "제외한 주제(KDC 3)" in rec["reason"], rec["reason"]
        print(f"4. 제외할 주제 '3 사회과학' 저장 → 사전 필터 excluded로 침묵, 에이전트 호출 없음 ({rec['reason']})")

    assert not http_calls, http_calls
    print("외부 호출 0번 (requests 차단·정보나루는 가짜 함수, LLM은 가짜 모델, LangSmith 추적 끔)")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
