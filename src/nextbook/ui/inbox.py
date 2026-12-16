"""Step 3-2: 알림함 페이지.

- 맨 위: 이번 주 묶음 (cards.weekly_digest)
- 알린 것(개입·묶음): 추천 카드와 판단 기록(판단·이유·확인한 사실·호출한 도구)을 최신순으로
- '근처에서 빌리기': 주 이용 도서관에 있지만 모두 대출 중이면, 기준점 반경 안에서 대출 가능한 도서관을 가까운 순으로.
  카드를 만들 때 조회한 결과(판단 기록에 저장됨)를 먼저 보여 주고, '근처 다시 찾기'를 누르면 nearby.py로 새로 조회한다.
- 알리지 않은 책(보류·침묵): 접힌 목록으로
판단 기록은 history_store.recent_decisions()로 읽는다. 화면을 그리는 것만으로는 정보나루를 호출하지 않는다.
"""

import streamlit as st

from nextbook import cards, history_store, library_api, nearby, profile_store
from nextbook.events import KST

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
    "already_read": "이미 읽은 책", "excluded": "제외 조건", "rejected_before": "전에 거절함",
    "repeat_limit": "반복 알림 한도", "quiet_mode": "알림 강도 '조용'",
}
ALERT_LABELS = {"quiet": "조용", "normal": "보통", "active": "적극"}
STATUS_ICONS = {"available": "✅", "on_loan": "⏳", "not_held": "❌", "unknown": "❔",
                "due_soon": "📅", "finished": "📖"}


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
    name = w.get("lib_name") or f"도서관 {w['lib_code']}"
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

def _digest_section(user_id: str) -> None:
    st.header("이번 주 묶음")
    digest = cards.weekly_digest(user_id)
    st.caption(f"최근 7일 동안 바로 알리지 않고 모아 둔 추천 {digest['count']}권 (도서관별)")
    if not digest["count"]:
        st.info(digest["summary"])
        return
    for line in digest["summary"].split("\n"):
        st.markdown(f"📦 {line}")


def _nearby_section(row: dict, card: dict, profile: dict) -> None:
    s = st.session_state
    st.markdown("**근처에서 빌리기** — 주 이용 도서관에서는 지금 대출 중입니다.")
    point = profile.get("home_point")
    if not point:
        st.caption("선호 설정에서 근처 도서관 기준점을 정하면 반경 안의 다른 도서관을 찾아 드립니다.")
        return
    radius = profile.get("nearby_radius_km", profile_store.DEFAULT_RADIUS_KM)
    live = s.setdefault("i_nearby", {}).get(row["id"])
    if isinstance(live, str):
        st.warning(live)
        live = None
    libs, basis = (live, "방금 조회") if live is not None else (stored_nearby(card), "카드를 만들 때 조회")
    if libs:
        for lib in libs:
            st.markdown(f"- 📍 {lib.get('lib_name') or lib['lib_code']} — {lib['distance_km']}km, 대출 가능")
    else:
        st.caption(f"기준점({point.get('label') or '설정한 위치'}) 반경 {radius}km 안에 대출 가능한 도서관을 찾지 못했습니다.")
    st.caption(f"{basis} · 반경 {radius}km · 가까운 순 · 대출 가능 여부는 전날 기준")
    st.button("근처 다시 찾기", key=f"i_near_{row['id']}", on_click=_search_nearby,
              args=(row["id"], card["book"]["isbn13"], profile))


def _search_nearby(decision_id: int, isbn13: str, profile: dict) -> None:
    store = st.session_state.setdefault("i_nearby", {})
    try:
        store[decision_id] = search_nearby(isbn13, profile)
    except library_api.LibraryAPIError as e:
        store[decision_id] = f"근처 도서관 조회 실패: {e}"
    except Exception as e:
        store[decision_id] = f"근처 도서관 조회 실패: {type(e).__name__}: {e}"


def _card(row: dict, profile: dict) -> None:
    card = (row.get("detail") or {}).get("card")
    with st.container(border=True, key=f"i_card_{row['id']}"):
        if card:
            book = card["book"]
            st.markdown(f"#### 『{book.get('title') or book.get('isbn13')}』")
            meta = [x for x in (book.get("authors"), book.get("publisher")) if x]
            if book.get("class_no"):
                meta.append(f"KDC {book['class_no']}" + (f" {book['class_nm']}" if book.get("class_nm") else ""))
            if meta:
                st.caption(" · ".join(meta))
        else:
            st.markdown(f"#### ISBN {row.get('isbn13') or '없음'}")
        st.caption(f"{when(row)} · {EVENT_LABELS.get(row['event_type'], row['event_type'])} · "
                   f"{DECISION_LABELS.get(row['decision'], row['decision'])}")
        if card:
            st.markdown(f"{STATUS_ICONS.get(card.get('status'), '')} **{card['status_text']}**")
            st.markdown(f"**추천 이유:** {card['reason']}")
            if card.get("where"):
                st.markdown("**조회한 도서관**\n" + "\n".join(where_line(w) for w in card["where"]))
            if main_on_loan(card):
                _nearby_section(row, card, profile)
        else:
            st.warning("카드를 만들지 못했습니다. 판단 기록만 보여 줍니다.")
        with st.expander("판단 기록"):
            st.markdown("\n\n".join(record_lines(row)))


def _quiet_section(rows: list[dict]) -> None:
    with st.expander(f"알리지 않은 책 ({len(rows)}건)", expanded=False):
        st.caption("보류·침묵한 판단입니다. 왜 알리지 않았는지 확인할 수 있습니다.")
        if not rows:
            st.markdown("알리지 않은 책이 없습니다.")
        for row in rows:
            st.markdown(f"**{DECISION_LABELS.get(row['decision'])}** · "
                        f"{EVENT_LABELS.get(row['event_type'], row['event_type'])} · {when(row)} · "
                        f"ISBN {row.get('isbn13') or '없음'}")
            st.markdown("\n\n".join(record_lines(row)))
            st.divider()


def render() -> None:
    s = st.session_state
    st.title("알림함")
    default = (s.get("s_base") or {}).get("user_id") or DEFAULT_USER
    with st.sidebar:
        user_id = st.text_input("사용자 ID", value=default, key="i_user_id").strip()
        st.button("새로 고침", key="i_refresh")
    try:
        profile = profile_store.load_profile(user_id)
        if profile is None:
            st.error(f"'{user_id}' 프로필이 없습니다.")
            return
        rows = history_store.recent_decisions(user_id, limit=LIMIT)
        _digest_section(user_id)
    except Exception as e:  # DB 미설정·연결 실패
        st.error(f"판단 기록을 불러오지 못했습니다: {e}")
        return

    shown, quiet = split_decisions(rows)
    st.header("알림")
    st.caption(f"최근 판단 {len(rows)}건 중 알린 것 {len(shown)}건 · 최신순")
    if not shown:
        st.info("아직 알린 책이 없습니다.")
    for row in shown:
        _card(row, profile)
    _quiet_section(quiet)
