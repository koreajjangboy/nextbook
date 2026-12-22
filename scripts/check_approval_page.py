"""알림함과 외부 행동(예약 안내·메일 알림·카톡 알림) 승인을 streamlit.testing.v1.AppTest로 검사한다.

12/22부터 화면에 '승인 대기' 칸이 없다. 환경설정 '알아서 해 줄 일'에 체크한 행동은 미리 허락한 것으로 보고
알아서 실행하고, 체크하지 않은 행동은 하지 않는다 (승인 요청은 기록에만 남고 실행되지 않음).
가짜 모델 에이전트가 행동을 제안한 판단 4건을 임시 DB 스키마에 넣고:
1. 알림함에 '승인 대기'·승인 버튼이 없고, 체크하지 않은 행동은 실행되지 않음
2. '알아서 해 줄 일'에 체크한 행동(approval_required에서 빠짐)은 제안되자마자 실행되어 결과물 파일이 생김
3. 이 행동만 거절(actions.reject scope="action", 명령·기록용): 그 책 알림은 계속, 같은 행동은 다시 요청하지 않음
4. 이 책 관심 없음(scope="book"): 다음 이벤트는 사전 필터에서 침묵(rejected_before), LLM 판단 없음, 화면에 안 보임
정보나루 응답은 가짜 함수로, LLM은 GenericFakeChatModel로 대체한다. requests를 막아 두고 외부 호출이 0번인지 확인한다.
결과물은 임시 폴더에 쓰고 끝나면 지운다.
실행: uv run python scripts/check_approval_page.py
"""

import os
import shutil
import sys
import tempfile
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
from langchain_core.messages import AIMessage  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from nextbook import actions, db, history_store as hs, judge, library_api, nearby, prefilter  # noqa: E402
from nextbook import profile_store as ps, replay  # noqa: E402
from nextbook.events import validate  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")
USER = "demo"  # data/profiles/demo.json: 주 이용 도서관 111009·111314·111525, 두 행동 모두 승인 필요
GURO, NURI = "111009", "111525"
AVAIL, ONLOAN, STALE, DISMISS = "9780000000701", "9780000000702", "9780000000703", "9780000000704"
TITLES = {AVAIL: "승인할 AI 책", ONLOAN: "메일만 거절할 대출 중인 책", STALE: "다른 창에서 처리한 책",
          DISMISS: "관심 없는 책"}
HOLDINGS = {(NURI, AVAIL): (True, True), (NURI, ONLOAN): (True, False), (GURO, STALE): (True, True),
            (NURI, DISMISS): (True, True)}
OUT = Path(tempfile.mkdtemp(prefix="nextbook_approval_page_"))
http_calls: list[str] = []
_seq = iter(range(1000))


def no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def fake_exists(lib_code, isbn13):
    has, avail = HOLDINGS.get((lib_code, isbn13), (False, False))
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": has, "loan_available": avail}


def fake_detail(isbn13):
    return {"bookname": TITLES.get(isbn13, "상세 제목"), "authors": "가상 저자", "publisher": "가상 출판사",
            "class_no": "004", "class_nm": "전산학"}


def fake_nearby(isbn13, lat, lon, radius):
    return {"isbn13": isbn13, "holding": []}


def raw_event(event_type, isbn, lib=NURI, **extra):
    return {"event_id": f"appr{next(_seq)}", "user_id": USER, "type": event_type,
            "occurred_at": "2026-12-16T09:00:00+09:00", "source": "replay",
            "payload": {"lib_code": lib, "book": {"isbn13": isbn, "bookname": TITLES[isbn]}} | extra}


def popularity_event(isbn):
    return raw_event("popularity_change", isbn, rank=3, previous_rank=40, basis="2026-12")


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def fake_agent(action, reason):
    """행동을 제안하는 Judgment로 바로 답하는 가짜 모델 에이전트."""
    return judge.build_judge_agent(model=FakeToolModel(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "Judgment", "id": f"j{next(_seq)}", "args": {
            "decision": "act", "urgent": True, "reason": reason, "evidence": ["관심 키워드 '인공지능'"],
            "proposed_action": action}}]),
    ])))


def seed() -> dict:
    """행동을 제안한 판단 4건을 넣는다. 돌려주는 값: 책 → 승인 요청 id."""
    db.migrate()
    ps.load_profile(USER)  # demo.json을 임시 스키마에 저장
    ids = {}
    for isbn, lib, action, reason in (
            (AVAIL, NURI, "reservation_guide", "관심 주제와 맞는 신착이라 빌리는 방법을 안내"),
            (ONLOAN, NURI, "email_draft", "대출 중이라 메일 초안으로 정리"),
            (STALE, GURO, "reservation_guide", "바로 빌릴 수 있음"),
            (DISMISS, NURI, "reservation_guide", "관심 키워드와 맞는 신착")):
        o = judge.judge(validate(raw_event("new_arrival", isbn, lib)), fake_agent(action, reason))
        assert o.action and o.action["status"] == "pending", o.action
        ids[isbn] = o.action["approval_id"]
    return ids


def run(target) -> AppTest:
    at = target.run()
    assert not at.exception, at.exception
    return at


def open_inbox(user=None) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    run(at)
    at = run(at.switch_page("inbox_page.py"))
    if user:
        at.session_state["nb_user"] = user  # 사용자 ID 칸은 없음 (theme.session_user)
        run(at)
    return at


def texts(node) -> list[str]:
    return [m.value for m in node.markdown] + [c.value for c in node.caption]


def button_keys(at) -> set[str]:
    return {b.key for b in at.button if b.key}


def check_no_approval_ui(at, ids: dict) -> None:
    headers = [h.value for h in at.header]
    assert "승인 대기" not in headers, headers
    assert not [k for k in button_keys(at) if k.startswith(("i_approve_", "i_reject_", "i_dismiss_"))]
    assert all(hs.get_approval(a)["status"] == "pending" for a in ids.values()), "체크하지 않은 행동은 그대로 대기"
    assert not list(OUT.glob("*")), "체크하지 않은 행동은 실행하지 않음"
    print("승인 대기 칸 없음 OK (버튼 없음, 체크하지 않은 행동은 실행하지 않음)")


def check_preapproved() -> None:
    """'알아서 해 줄 일'에 메일 알림을 체크(= approval_required에서 뺌)하면 제안되자마자 실행.
    예약 안내는 화면에 없어 늘 approval_required에 있음 (12/22)."""
    profile = ps.load_profile(USER)
    ps.save_profile({**profile, "approval_required": ["reservation_guide", "kakao_message"]})
    o = judge.judge(validate(popularity_event(AVAIL)), fake_agent("email_draft", "메일로"))
    assert o.action["status"] == "approved", o.action
    assert (ROOT / o.action["result"]["output"]).exists() or Path(o.action["result"]["output"]).exists(), o.action
    o = judge.judge(validate(popularity_event(AVAIL)), fake_agent("kakao_message", "카톡으로"))
    assert o.action["status"] == "pending", "체크하지 않은 행동은 실행하지 않고 기록만"
    o = judge.judge(validate(popularity_event(STALE)), fake_agent("reservation_guide", "예약 권함"))
    assert o.action["status"] == "pending", "화면에 없는 예약 안내는 실행하지 않음"
    ps.save_profile(profile)
    print("알아서 해 줄 일 OK (체크한 메일 알림은 바로 실행, 체크 안 한 카톡 알림·화면에 없는 예약 안내는 실행 안 함)")


def check_action_rejected_effect() -> None:
    """이 행동만 거절한 책: 알림은 계속 (rejected_before 아님), 같은 행동은 다시 요청을 만들지 않음."""
    profile = ps.load_profile(USER)
    for isbn in (ONLOAN, AVAIL, STALE):  # 신착·인기 순위는 반복 한도(1번)에는 걸릴 수 있음
        v = prefilter.check(validate(popularity_event(isbn)), profile)
        assert v is None or v.rule != "rejected_before", (isbn, v)
    o = judge.judge(validate(popularity_event(ONLOAN)), fake_agent("email_draft", "인기 급상승"))
    assert o.decision == "act" and o.action["status"] == "skipped", o.action
    assert not hs.pending_approvals(USER), "거절한 행동은 승인 요청을 만들지 않음"
    o = judge.judge(validate(popularity_event(ONLOAN)), fake_agent("reservation_guide", "예약 권함"))
    assert o.action["status"] == "pending", "다른 행동은 제안 가능"
    actions.reject(o.action["approval_id"])  # 아래 '승인 대기 없음' 확인을 위해 정리
    print("이 행동만 거절 반영 OK (책 알림은 계속, 같은 행동은 요청 안 만듦, 다른 행동은 제안 가능)")


def check_rejected_before() -> None:
    profile = ps.load_profile(USER)
    v = prefilter.check(validate(raw_event("new_arrival", DISMISS)), profile)
    assert v and v.rule == "rejected_before", v

    # 처리 흐름(재생기 → 사전 필터 → 판단)에서도 관심 없다고 한 책은 LLM 판단으로 넘어가지 않음
    llm_calls = []
    handler = prefilter.make_handler(lambda e: llm_calls.append(e.isbn13))
    report = replay.process([raw_event("new_arrival", DISMISS)], handler)
    assert not report.rejected, report.rejected
    assert not llm_calls, llm_calls
    last = hs.decisions_for_book(USER, DISMISS, limit=1)[0]
    assert last["decision"] == "silent" and "관심 없음으로 거절함" in last["reason"], last

    # 알림함: 침묵은 화면에 없음 (12/22)
    at = open_inbox()
    assert last["reason"] not in "\n".join(texts(at)), "침묵한 책은 화면에 없음"
    assert not [e for e in at.expander if e.label.startswith("알리지 않은 책")]
    print("이 책 관심 없음 반영 OK (다음 이벤트는 사전 필터 rejected_before로 침묵, LLM 호출 없음, 화면에 안 보임)")


def check_other_user() -> None:
    at = open_inbox("sample")  # 승인 요청 없는 사용자
    assert "승인 대기" not in [h.value for h in at.header]
    print("승인 요청 없는 사용자 OK ('승인 대기' 안 보임)")


def main() -> None:
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(library_api, "book_exists", fake_exists), \
         mock.patch.object(library_api, "book_detail", fake_detail), \
         mock.patch.object(nearby, "find_nearby_available", fake_nearby), \
         mock.patch.object(actions, "OUTPUT_DIR", OUT), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        ids = seed()
        print(f"행동을 제안한 판단 4건 저장 (승인 요청 #{', #'.join(map(str, ids.values()))})")
        at = open_inbox()
        check_no_approval_ui(at, ids)
        actions.reject(ids[ONLOAN], "메일은 필요 없어요", scope="action")  # 명령·기록으로 하는 거절 (화면에는 없음)
        actions.reject(ids[DISMISS], "관심 없음", scope="book")
        check_preapproved()
        for row in hs.pending_approvals(USER):  # 체크하지 않아 남은 요청은 정리 (아래 '대기 없음' 확인용)
            actions.reject(row["id"])
        check_action_rejected_effect()
        check_rejected_before()
        check_other_user()
    assert not http_calls, http_calls
    print("외부 호출 0번")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        shutil.rmtree(OUT, ignore_errors=True)
