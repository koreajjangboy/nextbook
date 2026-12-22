"""Step 3-2: 알림함 페이지.

- 맨 위: 이번 주 묶음 (cards.weekly_digest)
- 알린 것(개입·묶음): 추천 카드와 판단 기록(판단·이유·확인한 사실·호출한 도구)을 최신순으로
- '근처에서 빌리기': 주 이용 도서관에 있지만 모두 대출 중이면, 기준점 반경 안에서 대출 가능한 도서관을 가까운 순으로.
  카드를 만들 때 조회한 결과(판단 기록에 저장됨)를 먼저 보여 주고, '근처 다시 찾기'를 누르면 nearby.py로 새로 조회한다.
- 알리지 않은 책(보류·침묵): 접힌 목록으로
- (Step 3-3) 승인 대기: 에이전트가 제안한 외부 행동(approvals, pending)을 미리보기와
  [승인] [이 행동만 거절] [이 책 관심 없음] 버튼으로.
  승인하면 actions.approve()로 미리보기 그대로 실행하고 결과물 경로를 보여 준다.
  거절은 actions.reject()로 기록한다. 이 행동만 거절하면 이 책에 같은 행동을 다시 제안하지 않고(알림은 계속),
  이 책 관심 없음이면 같은 책은 다음부터 사전 필터에서 침묵한다 (rejected_before).
  승인 흐름은 actions.py 방식 그대로다 (Deep Agents interrupt_on을 쓰지 않음).
화면 테마는 보고 있는 사용자의 프로필(ui_theme, 선호 설정 '내 책 고르기')을 따른다.
판단 기록은 history_store.recent_decisions()로 읽는다. 화면을 그리는 것만으로는 정보나루를 호출하지 않는다.
"""

import html
from datetime import datetime, timedelta

import streamlit as st

from nextbook import actions, cards, history_store, library_api, library_store, nearby, profile_store
from nextbook.events import KST
from nextbook.names import short_library_name, with_object_particle
from nextbook.ui import book_search, theme

DEFAULT_USER = "demo"
LIMIT = 100  # 한 번에 보여 줄 최근 판단 수

DECISION_LABELS = {"act": "개입 — 바로 알림", "digest": "묶음 — 이번 주 묶음",
                   "hold": "보류", "silent": "침묵"}
EVENT_LABELS = {
    "new_arrival": "신착", "wishlist_available": "찜한 책 대출 가능", "due_soon": "반납 기한",
    "popularity_change": "인기 순위 변화", "finished_reading": "다 읽음",
}
RULE_LABELS = {  # 사전 필터 규칙 (prefilter.py)
    "already_returned": "이미 반납함", "not_in_wishlist": "찜 해제", "already_borrowed": "이미 대출 중",
    "already_read": "이미 읽은 책", "excluded": "제외 조건", "rejected_before": "관심 없음으로 거절함",
    "repeat_limit": "반복 알림 한도", "quiet_mode": "알림 강도 '조용'",
}
ALERT_LABELS = {"quiet": "조용", "normal": "보통", "active": "적극"}
# 상태·목록 앞에 이모지 아이콘을 붙이지 않는다 (책 테마 디자인 원칙). 꾸밈은 테마 CSS가 맡는다.


# ---- 화면과 상관없는 정리 (검사에서 직접 부름) ----

def split_decisions(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(알린 것: 개입·묶음, 알리지 않은 것: 보류·침묵). 순서는 그대로 (최신순)."""
    shown = [r for r in rows if r["decision"] in history_store.NOTIFIED]
    quiet = [r for r in rows if r["decision"] not in history_store.NOTIFIED]
    return shown, quiet


def main_on_loan(card: dict | None) -> bool:
    """주 이용 도서관 중 소장한 곳은 있는데 지금 빌릴 수 있는 곳이 없는지 (= 대출 중)."""
    main = [w for w in (card or {}).get("where", []) if w.get("kind") == "main"]
    return (any(w.get("has_book") for w in main)
            and not any(w.get("loan_available") for w in main))


def nearby_options(libs: list[dict], exclude_codes=()) -> list[dict]:
    """대출 가능한 근처 도서관만 가까운 순으로. 주 이용 도서관(exclude_codes)은 뺀다."""
    exclude = {str(c) for c in exclude_codes}
    found = [x for x in libs if x.get("loan_available") is True and str(x.get("lib_code")) not in exclude]
    return sorted(found, key=lambda x: (x.get("distance_km") is None, x.get("distance_km") or 0))


def stored_nearby(card: dict) -> list[dict]:
    """카드를 만들 때 조회해 둔 근처 도서관 중 대출 가능한 곳 (가까운 순)."""
    return nearby_options([w for w in card.get("where", []) if w.get("kind") == "nearby"])


def search_nearby(isbn13: str, profile: dict) -> list[dict]:
    """nearby.py로 기준점 반경 안 대출 가능 도서관을 새로 찾는다 (정보나루 호출, 같은 날은 캐시)."""
    point = profile["home_point"]
    radius = profile.get("nearby_radius_km", profile_store.DEFAULT_RADIUS_KM)
    result = nearby.find_nearby_available(isbn13, point["lat"], point["lon"], radius)
    main_codes = [lib.get("lib_code") for lib in profile.get("libraries", [])]
    return nearby_options(result["holding"], exclude_codes=main_codes)


def short_date(row: dict) -> str:
    """카드 날짜 (월/일)."""
    return row["created_at"].astimezone(KST).strftime("%m/%d")


def status_for_user(text: str) -> str:
    """카드 상태 문장에서 사용자에게 필요 없는 꼬리(전날 기준 등)를 뗀다. 저장된 카드·실행 기록은 그대로."""
    return text.replace(" (전날 기준)", "").replace(" — 근처 도서관", "")


def available_html(card: dict) -> str:
    """표지 오른쪽 맨 위 줄 (12/22): 지금 빌릴 수 있는 도서관(주 이용 도서관 → 근처 도서관 순, 근처는 거리).
    없으면 '대출 불가능'. 도서관 정보가 없는 카드(반납 기한·다 읽음)는 상태 문장(반납일 D-n 등)."""
    where = card.get("where") or []
    if not where:
        return f'<span class="nb-status nb-status-unknown">{html.escape(card.get("status_text") or "")}</span>'
    names = []
    main = [w for w in where if w.get("kind") != "nearby"]
    near = sorted((w for w in where if w.get("kind") == "nearby"),
                  key=lambda w: (w.get("distance_km") is None, w.get("distance_km") or 0))
    for w in main + near:  # 주 이용 도서관 먼저, 근처는 가까운 순
        if w.get("loan_available"):
            name = short_library_name(w.get("lib_name")) or f"도서관 {w['lib_code']}"
            if w.get("kind") == "nearby" and w.get("distance_km") is not None:
                name += f" {w['distance_km']}km"
            if name not in names:
                names.append(name)
    if not names:
        return '<span class="nb-status nb-status-on_loan">대출 불가능</span>'
    return ('<span class="nb-status nb-status-available">대출 가능</span> '
            f'<span class="nb-card-libs">{html.escape(" · ".join(names))}</span>')


def reserve_library(card: dict) -> dict | None:
    """'예약' 단추를 붙일 도서관 (12/22): 주 이용 도서관 어디서도 지금 빌릴 수 없고, 소장했지만 대출 중인 곳이 있으면
    그중 우선순위가 가장 높은 곳. 없으면 None (빌릴 수 있거나 아무 데도 없으면 예약할 일이 없음)."""
    main = [w for w in (card.get("where") or []) if w.get("kind") != "nearby"]
    if any(w.get("loan_available") for w in main):
        return None
    return next((w for w in main if w.get("has_book") and not w.get("loan_available")), None)


def reserve_html(card: dict, homepages: dict[str, str]) -> str:
    """도서관 홈페이지로 가는 '예약' 단추 (새 탭). 예약 방식이 도서관마다 달라 홈페이지 첫 화면으로만 잇는다.
    홈페이지 주소가 없으면 빈 문자열."""
    w = reserve_library(card)
    url = homepages.get(str(w["lib_code"])) if w else None
    if not url:
        return ""
    name = short_library_name(w.get("lib_name")) or f"도서관 {w['lib_code']}"
    return (f'<a class="nb-reserve" href="{html.escape(url, quote=True)}" target="_blank" rel="noopener" '
            f'title="{html.escape(name)} 홈페이지에서 예약 (새 탭)">{html.escape(name)} 예약</a>')


def _reserve_homepages(card: dict | None) -> dict[str, str]:
    w = reserve_library(card) if card else None
    if not w:
        return {}
    try:
        return library_store.library_homepages([w["lib_code"]])
    except Exception:  # 홈페이지를 못 읽으면 단추 없이
        return {}


def when(row: dict) -> str:
    return row["created_at"].astimezone(KST).strftime("%m/%d %H:%M")


def record_lines(row: dict) -> list[str]:
    """판단 기록을 사람이 읽는 줄로: 판단 / 이유 / 확인한 사실 / 호출한 도구."""
    d = row.get("detail") or {}
    label = DECISION_LABELS.get(row["decision"], row["decision"])
    if d.get("stage") == "prefilter":
        rule = d.get("rule")
        how = f"사전 필터 규칙 '{RULE_LABELS.get(rule, rule)}' (LLM에 묻지 않음)"
    elif d.get("stage") == "agent":
        bits = [f"에이전트 판단 `{d.get('agent_decision')}`"]
        if d.get("agent_decision") == "act":
            bits.append("급함" if d.get("urgent") else "급하지 않음")
        if d.get("alert_level"):
            bits.append(f"알림 강도 {ALERT_LABELS.get(d['alert_level'], d['alert_level'])}")
        how = ", ".join(bits)
    else:
        how = "기록 방식 알 수 없음"
    lines = [f"**판단:** {label} — {how}", f"**이유:** {row['reason']}"]
    evidence = d.get("evidence") or []
    lines.append("**확인한 사실:** " + ("" if evidence else "없음"))
    lines += [f"- {x}" for x in evidence]
    tools = d.get("tools_called") or []
    lines.append("**호출한 도구:** " + (", ".join(f"`{t}`" for t in tools) if tools else "없음"))
    if d.get("proposed_action") not in (None, "none"):
        lines.append(f"**제안한 행동:** `{d['proposed_action']}` (승인 전에는 실행하지 않음)")
    if d.get("card_error"):
        lines.append(f"**카드 오류:** {d['card_error']}")
    return lines


def where_line(w: dict) -> str:
    name = short_library_name(w.get("lib_name")) or f"도서관 {w['lib_code']}"
    if w.get("distance_km") is not None:
        name += f" (근처 {w['distance_km']}km)"
    if w.get("loan_available"):
        state = "대출 가능"
    elif w.get("has_book"):
        state = "대출 중"
    elif w.get("has_book") is False:
        state = "소장 안 함"
    else:
        state = "확인하지 못함"
    return f"- {name}: {state}"


# ---- 화면 ----

def this_week_holds(rows: list[dict], days: int = 7, now=None) -> list[dict]:
    """이번 주(최근 days일) 보류된 책. '이번 주 묶음' 아래 '확인해 볼 만한 책'으로 따로 보인다 (알림함에만 둠)."""
    now = now or datetime.now(KST)
    since = now - timedelta(days=days)
    return [r for r in rows if r["decision"] == "hold" and r["created_at"] >= since]


def _book_title(isbn: str | None) -> str:
    """보류 책 제목 (보류에는 카드가 없음). 도서 상세(30일 캐시)에서 세션에 한 번만, 못 받으면 빈 값."""
    if not isbn:
        return ""
    store = st.session_state.setdefault("i_titles", {})
    if isbn not in store:
        try:
            store[isbn] = str(library_api.book_detail(isbn).get("bookname") or "").strip()
        except Exception:
            store[isbn] = ""
    return store[isbn]


def _digest_section(digest: dict, holds: list[dict]) -> None:
    st.header("이번 주 묶음")
    if not digest["count"]:
        st.info(digest["summary"])
    else:
        for line in digest["summary"].split("\n"):
            st.markdown(f"- {line}")
    if holds:  # 보류: 관심과 일부만 맞거나 판단이 어려운 책. 알리지 않고 여기에만 둔다 (추천과 구분)
        with st.container(key="i_holds"):
            st.markdown(f"**확인해 볼 만한 책** {len(holds)}권")
            st.caption("관심과 일부만 맞아 알리지 않고 여기에만 둔 책이에요.")
            for r in holds:
                title = book_search.short_title(_book_title(r.get("isbn13")))
                st.markdown(f"- 『{title}』 — {r['reason']}" if title else f"- {r['reason']}")


def _approval_section(user_id: str, pending: list[dict]) -> None:
    """승인 대기 중인 외부 행동. 대기 중인 요청도 방금 처리한 결과도 없으면 그리지 않는다."""
    done = [m for m in st.session_state.get("i_approval_msgs", []) if m["user_id"] == user_id]
    if not pending and not done:
        return
    st.header("승인 대기")
    st.caption("승인하면 미리보기 내용 그대로 실행해요.")
    for m in done:
        (st.success if m["kind"] == "approved" else st.info if m["kind"] == "rejected" else st.warning)(m["text"])
    if not pending:
        st.caption("대기 중인 승인 요청이 없습니다.")
    for row in pending:
        _approval_item(row)


def _approval_item(row: dict) -> None:
    payload = row.get("payload") or {}
    preview = payload.get("preview") or {}
    label = payload.get("label") or actions.ACTIONS.get(row["action"], row["action"])
    aid = row["id"]
    with st.container(border=True, key=f"i_approval_{aid}"):
        st.markdown(f"**{label}** — {actions.display_title(label, preview.get('title') or row['action'])}")
        st.caption(f"{row['requested_at'].astimezone(KST):%m/%d}")
        if payload.get("rationale"):
            st.markdown(payload["rationale"])
        with st.expander("미리보기", expanded=True):
            st.markdown(preview.get("content") or "미리보기가 없습니다.")
        st.text_input("거절 메모 (선택)", key=f"i_note_{aid}")
        st.caption(f"'이 행동만 거절': {with_object_particle(label)} 다시 묻지 않음 · '이 책 관심 없음': 이 책은 더 알리지 않음")
        c1, c2, c3 = st.columns(3)
        c1.button("승인", key=f"i_approve_{aid}", type="primary", on_click=_decide,
                  args=(row["user_id"], aid, "approve", label))
        c2.button("이 행동만 거절", key=f"i_reject_{aid}", on_click=_decide,
                  args=(row["user_id"], aid, "action", label))
        c3.button("이 책 관심 없음", key=f"i_dismiss_{aid}", on_click=_decide,
                  args=(row["user_id"], aid, "book", label))


def _decide(user_id: str, approval_id: int, choice: str, label: str) -> None:
    """버튼 콜백: actions.py의 승인·거절 함수를 그대로 부른다.
    choice: "approve" 승인 / "action" 이 행동만 거절 / "book" 이 책 관심 없음."""
    s = st.session_state
    msgs = s.setdefault("i_approval_msgs", [])
    try:
        if choice == "approve":
            result = actions.approve(approval_id)
            msgs.append({"user_id": user_id, "kind": "approved",
                         "text": f"#{approval_id} {label} 승인하고 실행함 → 결과물: `{result['output']}`"})
        else:
            note = (s.get(f"i_note_{approval_id}") or "").strip() or None
            actions.reject(approval_id, note, scope=choice)
            text = (f"#{approval_id} {label}만 거절함. 이 책에 같은 행동을 다시 제안하지 않습니다 (책 알림은 계속)."
                    if choice == "action" else
                    f"#{approval_id} 이 책 관심 없음으로 거절함. 같은 책은 다음부터 알리지 않습니다.")
            msgs.append({"user_id": user_id, "kind": "rejected", "text": text})
    except ValueError as e:  # 이미 승인·거절된 요청 (다른 창에서 처리 등)
        msgs.append({"user_id": user_id, "kind": "error", "text": f"#{approval_id} 처리하지 못함: {e}"})
    except Exception as e:
        msgs.append({"user_id": user_id, "kind": "error",
                     "text": f"#{approval_id} 처리하지 못함: {type(e).__name__}: {e}"})


def _nearby_section(row: dict, card: dict, profile: dict) -> None:
    s = st.session_state
    st.markdown("**근처에서 빌리기**")
    point = profile.get("home_point")
    if not point:
        st.caption("주 이용 도서관의 '근처에서 찾기'에서 기준점을 정하면 반경 안의 다른 도서관을 찾아 드립니다.")
        return
    radius = profile.get("nearby_radius_km", profile_store.DEFAULT_RADIUS_KM)
    live = s.setdefault("i_nearby", {}).get(row["id"])
    if isinstance(live, str):
        st.warning(live)
        live = None
    libs, basis = (live, "방금 조회") if live is not None else (stored_nearby(card), "카드를 만들 때 조회")
    if libs:
        for lib in libs:
            st.markdown(f"- {short_library_name(lib.get('lib_name')) or lib['lib_code']} — {lib['distance_km']}km, 대출 가능")
    else:
        st.caption(f"기준점({point.get('label') or '설정한 위치'}) 반경 {radius}km 안에 대출 가능한 도서관을 찾지 못했습니다.")
    st.caption(f"반경 {radius}km · 가까운 순")
    st.button("근처 다시 찾기", key=f"i_near_{row['id']}", on_click=_search_nearby,
              args=(row["id"], card["book"]["isbn13"], profile))


def _search_nearby(decision_id: int, isbn13: str, profile: dict) -> None:
    store = st.session_state.setdefault("i_nearby", {})
    try:
        store[decision_id] = search_nearby(isbn13, profile)
    except library_store.LibraryListEmpty as e:  # 목록이 비었으면 '조회 실패' 대신 만드는 명령을 안내 (U-4)
        store[decision_id] = str(e)
    except library_api.LibraryAPIError as e:
        store[decision_id] = f"근처 도서관 조회 실패: {e}"
    except Exception as e:
        store[decision_id] = f"근처 도서관 조회 실패: {type(e).__name__}: {e}"


def _card(row: dict, profile: dict) -> None:
    card = (row.get("detail") or {}).get("card")
    with st.container(border=True, key=f"i_card_{row['id']}"):
        # 윗줄: 왼쪽 표지(표지 사진이 없으면 테마 가죽 표지에 제목) + 오른쪽 제목·서지 (v7 디자인의 책 줄)
        title = (card or {}).get("book", {}).get("title") or row.get("isbn13") or ""
        cover_col, head_col = st.columns([0.27, 1], vertical_alignment="center")
        isbn = (card or {}).get("book", {}).get("isbn13") or row.get("isbn13")
        cover = book_search.cover_for(isbn)
        # 표지·제목을 누르면 도서 정보 (책 찾기와 같은 투명 버튼 겹치기, base.css st-key-b_link_*). 뒤로 → 알림함
        open_book = {"isbn13": isbn, "bookname": title, "bookImageURL": cover,
                     "authors": (card or {}).get("book", {}).get("authors"),
                     "publisher": (card or {}).get("book", {}).get("publisher")}

        def link(kind: str, inner) -> None:
            with st.container(key=f"b_link_{kind}_i{row['id']}"):
                inner()
                if isbn:
                    st.button(f"{title} 도서 정보", key=f"b_open_{kind}_i{row['id']}", on_click=book_search._open_book,
                              args=(open_book, "inbox"), help="도서 정보 보기")

        with cover_col:
            link("cover", lambda: st.markdown(book_search._cover({"bookname": title, "bookImageURL": cover}),
                                              unsafe_allow_html=True))
        with head_col:
            if card:
                book = card["book"]
                # 맨 위: 대출 가능한 도서관 (없으면 대출 불가능). 주 이용 도서관에서 대출 중이면 옆에 홈페이지 '예약' 단추
                reserve = reserve_html(card, _reserve_homepages(card))
                st.markdown(available_html(card) + (f" {reserve}" if reserve else ""), unsafe_allow_html=True)
                link("title", lambda: st.markdown(f"#### 『{book.get('title') or book.get('isbn13')}』"))
                meta = [x for x in (book.get("authors"), book.get("publisher")) if x]
                if meta:
                    st.caption(" · ".join(meta))
            else:
                st.markdown(f"#### ISBN {row.get('isbn13') or '없음'}")
        # 카드는 표지 + 오른쪽(대출 가능한 도서관, 제목, 지은이·출판사)만 (12/22). 무슨 일·상태 문장·이유·도서관별 펼침은
        # 두지 않음 (판단 이유는 실행 기록 records/에 남음)


def _quiet_section(rows: list[dict]) -> None:
    with st.expander(f"알리지 않은 책 ({len(rows)}건)", expanded=False):
        st.caption("알리지 않기로 한 책과 그 이유예요.")
        if not rows:
            st.markdown("알리지 않은 책이 없습니다.")
        for row in rows:  # 한 건씩 묶어(i_quiet_<id>) 윗줄은 작은 꼬리표, 아래는 '이름 / 값' 줄 (base.css)
            with st.container(key=f"i_quiet_{row['id']}"):
                st.markdown(f"**{EVENT_LABELS.get(row['event_type'], row['event_type'])}** · {short_date(row)}")
                st.markdown(row["reason"])  # 이유만 (판단 단계·도구 같은 내부 기록은 실행 기록 records/에)


def render() -> None:
    book_search._goto_book()  # 알림 카드의 표지·제목을 눌렀으면 도서 정보로
    st.session_state.pop("bk_back", None)  # 도서 정보에서 뒤로 돌아옴 (알림함은 늘 새로 그림)
    user_id = theme.session_user()
    try:
        profile = profile_store.load_profile(user_id)
    except Exception as e:  # DB 미설정·연결 실패
        theme.home_hero()
        st.error(f"판단 기록을 불러오지 못했습니다: {e}")
        return
    theme.home_hero((profile or {}).get("libraries"))
    if profile is None:
        st.error(f"'{user_id}' 프로필이 없습니다.")
        return
    # 이 사용자가 고른 책으로, 이벤트 기간이 끝났으면 이벤트 전 책으로 (다르면 새 CSS로 다시 실행)
    theme.use_profile(profile)
    try:
        rows = history_store.recent_decisions(user_id, limit=LIMIT)
        digest = cards.weekly_digest(user_id)
    except Exception as e:  # DB 미설정·연결 실패
        st.error(f"판단 기록을 불러오지 못했습니다: {e}")
        return

    # 12/22 기준: '알림'은 바로 알린 책(개입)만, '이번 주 묶음'은 급하지 않은 추천(묶음) + 따로 표시한 보류 책.
    # 침묵은 화면에 없음. 바로/묶음은 알림 강도가 정하고, 외부 행동은 환경설정 '알아서 해 줄 일'에 체크한 것만
    # 미리 허락한 것으로 보고 실행한다 (승인 대기 칸 없음). 판단 기록은 실행 기록(records/)에 남는다.
    shown = [r for r in rows if r["decision"] == "act"]
    st.header("알림")
    if not shown:
        st.info("아직 바로 알린 책이 없습니다.")
    for row in shown:
        _card(row, profile)
    _digest_section(digest, this_week_holds(rows))


def _shelf_preview(profile: dict) -> None:
    """홈의 '내 책장' 줄: 최근 담은 책 3권의 표지와 '전체 보기'(→ 내 책장 탭). 담은 책이 없으면 그리지 않는다."""
    books = list(reversed(profile.get("wishlist") or []))[:3]
    if not books:
        return
    with st.container(key="i_shelf_head", horizontal=True, vertical_alignment="center"):
        st.header("내 책장")
        with st.container(key="i_shelf_more", width="content"):
            st.page_link("favorites_page.py", label="전체 보기 ›")
    tiles = "".join(f'<div class="nb7-tile">{book_search._cover({"bookname": book_search.short_title(b.get("title") or b["isbn13"]), "bookImageURL": book_search.cover_for(b["isbn13"])})}</div>'
                    for b in books)
    st.markdown(f'<div class="nb7-shelf3">{tiles}</div>', unsafe_allow_html=True)
