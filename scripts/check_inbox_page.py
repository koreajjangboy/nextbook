"""Step 3-2 알림함 페이지를 streamlit.testing.v1.AppTest로 검사한다.

가짜 판단 기록(사전 필터 침묵 1건 + 가짜 모델 에이전트 판단 6건)을 임시 DB 스키마에 넣고,
알림함에 이번 주 묶음 · 추천 카드(최신순) · 판단 기록 · '근처에서 빌리기' · 알리지 않은 책 목록이 보이는지 확인한다.
정보나루 응답은 가짜 함수로, LLM은 GenericFakeChatModel로 대체한다. requests를 막아 두고 외부 호출이 0번인지 확인한다.
실행: uv run python scripts/check_inbox_page.py
"""

import os
import sys
import uuid
from datetime import datetime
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

from nextbook import cards, db, judge, library_api, nearby, prefilter, profile_store as ps  # noqa: E402
from nextbook.events import KST, validate  # noqa: E402
from nextbook.ui import inbox  # noqa: E402

APP = str(ROOT / "app" / "streamlit_app.py")
USER = "demo"  # data/profiles/demo.json: 주 이용 도서관 111009·111314·111525, 기준점 구로디지털단지역, 반경 3km
GURO, SEOUL, NURI = "111009", "111314", "111525"

# 가짜 책 (ISBN → 제목). READ와 WISH는 demo 프로필의 읽은 책·찜한 책
OLD, READ, AVAIL, HOLD, ONLOAN, WISH, NOVEL = (
    "9780000000601", "9791169095501", "9780000000602", "9780000000603",
    "9780000000604", "9788936434120", "9780000000605")
TITLES = {OLD: "지난달 데이터 책", READ: "이미 읽은 책", AVAIL: "새로 들어온 AI 책", HOLD: "애매한 통계 책",
          ONLOAN: "모두 대출 중인 책", WISH: "찜해 둔 책", NOVEL: "관심 밖 소설"}
# (도서관, 책) → (소장, 대출 가능). 없으면 미소장
HOLDINGS = {
    (GURO, OLD): (True, True),
    (NURI, AVAIL): (True, True),
    (NURI, ONLOAN): (True, False), (GURO, ONLOAN): (True, False),
}
# 근처 도서관: 카드를 만들 때 쓰는 결과와 '근처 다시 찾기'에서 쓰는 결과를 다르게 둬서 어느 쪽을 보여 주는지 구분
NEAR_AT_CARD = [  # nearby.find_nearby_available처럼 대출 가능 먼저 → 가까운 순
    {"lib_code": "N2", "lib_name": "근처둘째도서관", "distance_km": 0.8, "loan_available": True},
    {"lib_code": "N1", "lib_name": "근처첫째도서관", "distance_km": 2.1, "loan_available": True},
    {"lib_code": "N3", "lib_name": "근처대출중도서관", "distance_km": 0.5, "loan_available": False},
]
NEAR_LIVE = [
    {"lib_code": "N4", "lib_name": "새로찾은도서관", "distance_km": 0.3, "loan_available": True},
    {"lib_code": GURO, "lib_name": "서울특별시교육청구로도서관", "distance_km": 0.9, "loan_available": True},
    {"lib_code": "N2", "lib_name": "근처둘째도서관", "distance_km": 0.8, "loan_available": True},
    {"lib_code": "N3", "lib_name": "근처대출중도서관", "distance_km": 0.5, "loan_available": False},
]
state = {"live": False}
nearby_calls: list[tuple] = []
http_calls: list[str] = []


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
    nearby_calls.append((isbn13, lat, lon, radius))
    holding = NEAR_LIVE if state["live"] else NEAR_AT_CARD
    return {"isbn13": isbn13, "holding": [dict(x) for x in holding] if isbn13 == ONLOAN else []}


_seq = iter(range(1000))


def event(event_type, isbn, lib=NURI, **extra):
    payload = {"lib_code": lib, "book": {"isbn13": isbn, "bookname": TITLES[isbn]}} | extra
    return validate({"event_id": f"inbox{next(_seq)}", "user_id": USER, "type": event_type,
                     "occurred_at": "2026-12-16T09:00:00+09:00", "source": "replay", "payload": payload})


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def fake_agent(decision, urgent, reason, evidence):
    """프로필을 조회한 뒤 Judgment로 답하는 가짜 모델 에이전트."""
    return judge.build_judge_agent(model=FakeToolModel(messages=iter([
        AIMessage(content="", tool_calls=[{"name": "get_user_profile", "args": {"user_id": USER},
                                           "id": f"t{next(_seq)}"}]),
        AIMessage(content="", tool_calls=[{"name": "Judgment", "id": f"j{next(_seq)}", "args": {
            "decision": decision, "urgent": urgent, "reason": reason, "evidence": evidence}}]),
    ])))


def seed() -> dict:
    """판단 기록을 시간 순서대로 넣는다. 돌려주는 값: 책 → 판단 기록 id."""
    db.migrate()
    ps.load_profile(USER)  # demo.json을 임시 스키마에 저장
    ids = {}
    ids[OLD] = judge.judge(event("new_arrival", OLD, GURO),
                           fake_agent("act", False, "지난달 추천 이유", ["관심 키워드 '데이터'"])).decision_id
    with db.connect() as conn:  # 10일 전 기록 → 목록에는 보이지만 이번 주 묶음에서는 빠져야 함
        conn.execute("UPDATE decisions SET created_at = now() - interval '10 days' WHERE id = %s", (ids[OLD],))
    v = prefilter.apply(event("new_arrival", READ), ps.load_profile(USER))
    assert v and v.rule == "already_read", v
    ids[AVAIL] = judge.judge(event("new_arrival", AVAIL), fake_agent(
        "act", False, "관심 키워드 '인공지능'과 맞는 신착", ["관심 키워드 '인공지능'", "신대방누리도서관 대출 가능"])).decision_id
    ids[HOLD] = judge.judge(event("new_arrival", HOLD), fake_agent(
        "hold", False, "주제가 애매해 알림함에만 둠", ["KDC 310 통계"])).decision_id
    ids[ONLOAN] = judge.judge(event("new_arrival", ONLOAN), fake_agent(
        "act", False, "관심 주제와 맞지만 주 이용 도서관에서는 대출 중", ["관심 주제 KDC 0"])).decision_id
    ids[WISH] = judge.judge(event("wishlist_available", WISH, GURO, loan_available=True), fake_agent(
        "act", True, "찜한 책을 지금 빌릴 수 있음", ["찜한 책", "구로도서관 대출 가능"])).decision_id
    ids[NOVEL] = judge.judge(event("new_arrival", NOVEL), fake_agent(
        "silent", False, "선호 주제와 맞지 않는 소설", ["KDC 813 문학"])).decision_id
    return ids


def run(target) -> AppTest:
    at = target.run()
    assert not at.exception, at.exception
    return at


def open_inbox() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    run(at)
    return run(at.switch_page("inbox_page.py"))


def texts(node) -> list[str]:
    return [m.value for m in node.markdown] + [c.value for c in node.caption]


def near_lines(all_text: list[str]) -> list[str]:
    """'근처에서 빌리기'의 도서관 줄 (조회한 도서관 목록의 '- 이름 (근처 Nkm): 상태'와 구분)."""
    return [t for t in all_text if t.startswith("- ") and t.endswith("km, 대출 가능")]


def check_helpers() -> None:
    libs = [{"lib_code": "A", "distance_km": 2.0, "loan_available": True},
            {"lib_code": "B", "distance_km": 0.4, "loan_available": False},
            {"lib_code": "C", "distance_km": 0.7, "loan_available": True},
            {"lib_code": "M", "distance_km": 0.1, "loan_available": True}]
    assert [x["lib_code"] for x in inbox.nearby_options(libs, exclude_codes=["M"])] == ["C", "A"]
    on_loan = {"where": [{"kind": "main", "has_book": True, "loan_available": False},
                         {"kind": "main", "has_book": False, "loan_available": False},
                         {"kind": "nearby", "has_book": True, "loan_available": True}]}
    assert inbox.main_on_loan(on_loan)
    assert not inbox.main_on_loan({"where": [{"kind": "main", "has_book": True, "loan_available": True}]})
    assert not inbox.main_on_loan({"where": [{"kind": "main", "has_book": False, "loan_available": False}]})
    assert not inbox.main_on_loan({"where": []}) and not inbox.main_on_loan(None)
    print("정리 함수 OK (근처 도서관: 대출 가능만·가까운 순·주 이용 도서관 제외, 대출 중 판정)")


def check_page(ids: dict) -> None:
    at = open_inbox()
    assert any(t.key == "nb_home_q" for t in at.text_input), at.title
    all_text = texts(at)
    joined = "\n".join(all_text)

    # 1. v7 디자인 순서: 홈 머리 → 알림(책 줄 카드) → 내 책장 → 이번 주 묶음
    headers = [h.value for h in at.header]
    assert headers[0] == "알림" and "이번 주 묶음" in headers, headers
    assert headers.index("알림") < headers.index("이번 주 묶음"), headers
    digest = cards.weekly_digest(USER)
    assert digest["count"] == 2, digest["count"]  # AVAIL, ONLOAN (10일 전 OLD는 빠짐)
    assert "- 이번 주 신대방누리도서관에서 빌릴 책 1권: 『새로 들어온 AI 책』" in all_text, all_text
    assert "- 이번 주 근처둘째도서관에서 빌릴 책 1권: 『모두 대출 중인 책』" in all_text
    assert not any(t.startswith("- 이번 주") and TITLES[OLD] in t for t in all_text), "지난 기록은 묶음에서 빠짐"
    print("이번 주 묶음 OK (알림 아래, 도서관별, 7일 지난 기록 제외)")

    # 2. 추천 카드: 개입·묶음만, 최신순
    titles = [t for t in all_text if t.startswith("#### ")]
    assert titles == [f"#### 『{TITLES[b]}』" for b in (WISH, ONLOAN, AVAIL, OLD)], titles
    assert TITLES[HOLD] not in joined and TITLES[NOVEL] not in joined, "보류·침묵은 카드로 보이지 않음"
    assert "**구로도서관에서 바로 빌릴 수 있음 (전날 기준)**" in all_text, "'서울특별시교육청'은 떼고 보여 줌"
    assert "**추천 이유:** 관심 키워드 '인공지능'과 맞는 신착" in all_text
    assert any("가상 저자 · 가상 출판사 · KDC 004 전산학" == t for t in all_text)
    assert any("찜한 책 대출 가능 · 개입 — 바로 알림" in t for t in all_text)
    assert any("신착 · 묶음 — 이번 주 묶음" in t for t in all_text)
    print("추천 카드 OK (개입·묶음 4건, 최신순, 상태·이유·책 정보)")

    # 3. 판단 기록: 판단·이유·확인한 사실·호출한 도구
    records = [e for e in at.expander if e.label == "판단 기록"]
    assert len(records) == 4, [e.label for e in at.expander]
    wish = "\n".join(texts(records[0]))
    for part in ("**판단:** 개입 — 바로 알림 — 에이전트 판단 `act`, 급함, 알림 강도 보통",
                 "**이유:** 찜한 책을 지금 빌릴 수 있음", "- 구로도서관 대출 가능",
                 "**호출한 도구:** `get_user_profile`"):
        assert part in wish, (part, wish)
    assert "급하지 않음" in "\n".join(texts(records[2])), "AVAIL은 급하지 않아 묶음"
    print("판단 기록 OK (판단·이유·확인한 사실·호출한 도구)")

    # 4. 근처에서 빌리기: 대출 중인 책(ONLOAN)에만, 대출 가능 도서관을 가까운 순으로
    near = near_lines(all_text)
    assert near == ["- 근처둘째도서관 — 0.8km, 대출 가능", "- 근처첫째도서관 — 2.1km, 대출 가능"], near
    assert sum("근처에서 빌리기" in t for t in all_text) == 1, "대출 중인 카드 1장에만"
    assert any(t.startswith("카드를 만들 때 조회 · 반경 3km") for t in all_text)
    assert "- 구로도서관: 대출 중" in joined and "- 서울도서관: 소장 안 함" in joined
    print("근처에서 빌리기 OK (대출 중인 카드에만, 저장된 결과에서 대출 가능만 가까운 순)")

    # '근처 다시 찾기' → nearby.py로 새로 조회 (주 이용 도서관·대출 중 제외, 가까운 순)
    state["live"] = True
    nearby_calls.clear()
    run(at.button(key=f"i_near_{ids[ONLOAN]}").click())
    assert nearby_calls == [(ONLOAN, 37.48525, 126.90148, 3)], nearby_calls
    near = near_lines(texts(at))
    assert near == ["- 새로찾은도서관 — 0.3km, 대출 가능", "- 근처둘째도서관 — 0.8km, 대출 가능"], near
    assert any(t.startswith("방금 조회 · 반경 3km") for t in texts(at))
    print("근처 다시 찾기 OK (기준점·반경으로 nearby.py 호출, 결과를 가까운 순으로)")

    # 5. 알리지 않은 책: 접힌 목록, 보류 1건 + 침묵 2건(에이전트, 사전 필터) 최신순
    quiet = next(e for e in at.expander if e.label.startswith("알리지 않은 책"))
    assert quiet.label == "알리지 않은 책 (3건)" and not quiet.proto.expanded, quiet.label
    q = texts(quiet)
    heads = [t for t in q if t.startswith("**보류**") or t.startswith("**침묵**")]
    assert [h.split(" · ")[0] for h in heads] == ["**침묵**", "**보류**", "**침묵**"], heads
    assert all(h.endswith(f"ISBN {b}") for h, b in zip(heads, (NOVEL, HOLD, READ))), heads
    qj = "\n".join(q)
    assert "**이유:** 선호 주제와 맞지 않는 소설" in qj and "**이유:** 주제가 애매해 알림함에만 둠" in qj
    assert "사전 필터 규칙 '이미 읽은 책' (LLM에 묻지 않음)" in qj and f"'{TITLES[READ]}'은 이미 읽은 책" in qj
    assert "- KDC 813 문학" in qj
    print("알리지 않은 책 OK (접힘, 보류·침묵 3건, 이유와 사전 필터 규칙)")


def check_empty_and_unknown() -> None:
    at = open_inbox()
    at.sidebar.text_input(key="i_user_id").set_value("sample")  # data/profiles/sample.json, 판단 기록 없음
    run(at)
    assert any("이번 주에 모아 둔 추천이 없습니다" in x.value for x in at.info)
    assert any("아직 알린 책이 없습니다" in x.value for x in at.info)
    assert next(e for e in at.expander if e.label.startswith("알리지 않은 책")).label == "알리지 않은 책 (0건)"
    at.sidebar.text_input(key="i_user_id").set_value("no_such_user")
    run(at)
    assert any("no_such_user" in e.value for e in at.error)
    print("빈 알림함·없는 사용자 OK")


def main() -> None:
    with mock.patch.object(library_api, "DATA4LIBRARY_API_KEY", ""), \
         mock.patch.object(library_api, "MODE", "cache"), \
         mock.patch.object(library_api, "book_exists", fake_exists), \
         mock.patch.object(library_api, "book_detail", fake_detail), \
         mock.patch.object(nearby, "find_nearby_available", fake_nearby), \
         mock.patch.object(requests, "get", no_http), \
         mock.patch.object(requests, "post", no_http):
        check_helpers()
        ids = seed()
        print(f"가짜 판단 기록 7건 저장 ({datetime.now(KST):%H:%M})")
        check_page(ids)
        check_empty_and_unknown()
    assert not http_calls, http_calls
    print("외부 호출 0번")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
