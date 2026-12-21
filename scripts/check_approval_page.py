"""Step 3-3 알림함의 승인 대기(승인 / 이 행동만 거절 / 이 책 관심 없음 버튼)를 streamlit.testing.v1.AppTest로 검사한다.

가짜 모델 에이전트가 외부 행동(예약 안내·메일 초안)을 제안한 판단 4건을 임시 DB 스키마에 넣고:
1. 알림함에 '승인 대기'가 미리보기·제안 이유와 버튼 3개로 보이고, 승인 전에는 아무것도 실행하지 않음
2. [승인] → actions.approve()로 미리보기 그대로 결과물 파일을 만들고 경로를 화면에 보여 줌
3. [이 행동만 거절] → actions.reject(scope="action")로 거절과 메모를 기록.
   그 책은 계속 알릴 수 있고(rejected_before 아님), 같은 행동을 다시 제안하면 승인 요청을 만들지 않음
4. [이 책 관심 없음] → actions.reject(scope="book"). 그 책의 다음 이벤트는 사전 필터에서 침묵(rejected_before)하고
   LLM 판단으로 넘어가지 않음. 알림함의 '알리지 않은 책'에 '관심 없음으로 거절함'으로 보임
5. 이미 처리된 요청을 화면에서 다시 누르면 오류 없이 '처리하지 못함'. 승인한 책은 rejected_before에 걸리지 않음
승인 흐름은 actions.py 방식 그대로다 (Deep Agents interrupt_on을 쓰지 않음).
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
        at.sidebar.text_input(key="i_user_id").set_value(user)
        run(at)
    return at


def texts(node) -> list[str]:
    return [m.value for m in node.markdown] + [c.value for c in node.caption]


def button_keys(at) -> set[str]:
    return {b.key for b in at.button if b.key}


def check_pending_shown(at, ids: dict) -> None:
    headers = [h.value for h in at.header]
    # v7 디자인 순서: 알림 → (내 책장) → 이번 주 묶음 → 승인 대기
    order = [h for h in headers if h in ("알림", "이번 주 묶음", "승인 대기")]
    assert order == ["알림", "이번 주 묶음", "승인 대기"], headers
    all_text = texts(at)
    for isbn, aid in ids.items():
        row = hs.get_approval(aid)
        preview = row["payload"]["preview"]
        assert preview["content"] in all_text, (isbn, "미리보기 내용이 그대로 보여야 함")
        label = actions.ACTIONS[row["action"]]
        title = preview["title"].removeprefix(f"{label}: ")  # 행동 이름이 두 번 보이지 않게
        assert f"**{label}** — {title}" in all_text, (label, preview["title"])
        assert f"**제안 이유:** {row['payload']['rationale']}" in all_text
        assert {f"i_approve_{aid}", f"i_reject_{aid}", f"i_dismiss_{aid}"} <= button_keys(at), aid
    labels = {b.key: b.label for b in at.button if b.key}
    aid = ids[AVAIL]
    assert (labels[f"i_approve_{aid}"], labels[f"i_reject_{aid}"], labels[f"i_dismiss_{aid}"]) == (
        "승인", "이 행동만 거절", "이 책 관심 없음"), labels
    assert any(t.startswith("# 예약 안내: 『승인할 AI 책』") for t in all_text)
    assert any(t.startswith("# 메일 초안") and "발송되지 않았습니다" in t for t in all_text)
    assert any("'이 행동만 거절'은 이 책에 메일 초안을 다시 제안하지 않고" in t for t in all_text)
    previews = [e for e in at.expander if e.label.startswith("미리보기")]
    assert len(previews) == 4 and all(e.proto.expanded for e in previews), [e.label for e in at.expander]
    assert not list(OUT.glob("*")), "승인 전에 실행되면 안 됨"
    print("승인 대기 OK (묶음 다음·알림 앞, 4건, 미리보기·제안 이유·[승인] [이 행동만 거절] [이 책 관심 없음], 승인 전 실행 없음)")


def check_approve(at, aid: int) -> AppTest:
    preview = hs.get_approval(aid)["payload"]["preview"]
    at = run(at.button(key=f"i_approve_{aid}").click())
    row = hs.get_approval(aid)
    assert row["status"] == "approved" and row["payload"].get("result"), row
    out = Path(row["payload"]["result"]["output"])
    assert out == OUT / f"{aid}_reservation_guide.md" and out.exists(), out
    assert out.read_text(encoding="utf-8").strip() == preview["content"].strip(), "미리보기 그대로 실행"
    success = [x.value for x in at.success]
    assert any(f"#{aid}" in x and f"`{out}`" in x for x in success), success
    assert f"i_approve_{aid}" not in button_keys(at), "처리한 요청은 대기 목록에서 빠짐"
    print(f"승인 OK (actions.approve로 실행, 결과물 경로 표시: {out.name})")
    return at


def check_reject(at, aid: int, button: str, scope: str, note: str, message: str) -> AppTest:
    at.text_input(key=f"i_note_{aid}").input(note)
    at = run(at.button(key=f"{button}{aid}").click())
    row = hs.get_approval(aid)
    assert row["status"] == "rejected" and row["note"] == note and row["decided_at"], row
    assert row["payload"]["reject_scope"] == scope, row["payload"]
    assert not row["payload"].get("result") and not list(OUT.glob(f"{aid}_*")), "거절하면 실행하지 않음"
    assert any(f"#{aid}" in x.value and message in x.value for x in at.info), [x.value for x in at.info]
    assert not {f"i_reject_{aid}", f"i_dismiss_{aid}"} & button_keys(at)
    return at


def check_reject_action(at, aid: int) -> AppTest:
    at = check_reject(at, aid, "i_reject_", "action", "메일은 필요 없음", "메일 초안만 거절함")
    print("이 행동만 거절 OK (reject_scope=action·메모 기록, 실행하지 않음)")
    return at


def check_dismiss(at, aid: int) -> AppTest:
    at = check_reject(at, aid, "i_dismiss_", "book", "관심 없음", "이 책 관심 없음으로 거절함")
    print("이 책 관심 없음 OK (reject_scope=book·메모 기록, 실행하지 않음)")
    return at


def check_stale(at, aid: int) -> AppTest:
    """화면을 띄운 뒤 다른 곳(명령줄 등)에서 먼저 승인한 요청을 화면에서 거절하면 오류 없이 막힘."""
    actions.approve(aid)
    at = run(at.button(key=f"i_reject_{aid}").click())
    assert hs.get_approval(aid)["status"] == "approved", "이미 승인된 요청은 바뀌지 않음"
    assert any(f"#{aid} 처리하지 못함" in x.value for x in at.warning), [x.value for x in at.warning]
    assert "대기 중인 승인 요청이 없습니다." in texts(at)
    assert not [k for k in button_keys(at) if k.startswith(("i_approve_", "i_reject_", "i_dismiss_"))]
    print("이미 처리된 요청 OK (예외 없이 '처리하지 못함', 상태 그대로)")
    return at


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

    # 새 세션의 알림함: 대기 요청도 방금 처리한 결과도 없으니 '승인 대기'는 없고, 그 책은 '알리지 않은 책'에
    at = open_inbox()
    assert "승인 대기" not in [h.value for h in at.header]
    quiet = "\n".join(texts(next(e for e in at.expander if e.label.startswith("알리지 않은 책"))))
    assert "사전 필터 규칙 '관심 없음으로 거절함' (LLM에 묻지 않음)" in quiet and f"ISBN {DISMISS}" in quiet, quiet
    assert f"ISBN {ONLOAN}" not in quiet, "이 행동만 거절한 책은 침묵하지 않음"
    print("이 책 관심 없음 반영 OK (다음 이벤트는 사전 필터 rejected_before로 침묵, LLM 호출 없음, 알림함에 표시)")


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
        check_pending_shown(at, ids)
        at = check_approve(at, ids[AVAIL])
        at = check_reject_action(at, ids[ONLOAN])
        at = check_dismiss(at, ids[DISMISS])
        check_stale(at, ids[STALE])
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
