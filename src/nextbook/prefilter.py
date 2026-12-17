"""사전 필터: LLM에 묻기 전에 코드로 침묵을 결정한다.

규칙이 분명한 경우(이미 읽은 책, 이미 알린 책, 제외 조건, 거절한 책, 이미 해결된 건)는
LLM을 부르지 않고 침묵(silent)으로 기록한다. 판단이 일관되고, 토큰도 들지 않는다.
통과한 이벤트만 LLM 판단(Step 2-3)으로 넘어간다.

규칙은 위에서부터 순서대로 확인하고, 처음 걸린 규칙 하나를 근거로 남긴다.
"""

from dataclasses import dataclass
from typing import Callable

from nextbook import history_store, profile_store
from nextbook.events import Event

# 같은 책을 알릴 수 있는 최대 횟수 (개입 + 묶음). None이면 횟수 제한 없음.
REPEAT_LIMIT: dict[str, int | None] = {
    "new_arrival": 1,          # 신착은 한 번 알리면 끝
    "popularity_change": 1,
    "wishlist_available": 3,   # 찜한 책은 다시 대출 가능해질 때 몇 번 더 알려 줌
    "due_soon": None,          # 반납 기한은 D-3, D-1 단계로 이미 횟수가 정해짐
    "finished_reading": None,
}
# 사용자 자신의 일이라 거절·제외 조건과 무관하게 판단해야 하는 이벤트
OWN_ACTIVITY = ("due_soon", "finished_reading")


@dataclass(frozen=True)
class Verdict:
    decision: str  # 지금은 항상 "silent"
    rule: str      # 걸린 규칙 이름 (기록·통계용)
    reason: str    # 사용자에게 보여 줄 수 있는 한 문장


def _isbns(profile: dict, list_name: str) -> set[str]:
    return {b.get("isbn13") for b in profile.get(list_name, []) if b.get("isbn13")}


def _excluded(book: dict, exclude: dict) -> str | None:
    """제외 조건에 걸리면 그 이유를 돌려준다."""
    symbol = str(book.get("addition_symbol") or "")
    if symbol and symbol[0] in {str(c) for c in exclude.get("add_code", [])}:
        return f"제외한 독자 대상(ISBN 부가기호 {symbol[0]})"
    class_no = str(book.get("class_no") or "")
    for code in exclude.get("dtl_kdc", []):
        if class_no.startswith(str(code)):
            return f"제외한 주제(KDC {code})"
    text = " ".join(str(book.get(k) or "") for k in ("bookname", "description", "class_nm"))
    for keyword in exclude.get("keywords", []):
        if keyword and keyword in text:
            return f"제외 키워드 '{keyword}'"
    return None


excluded = _excluded  # 도서 검색 화면의 '선호 도서 검색'도 같은 제외 조건을 쓴다


def matches_interests(book: dict, interests: dict | None) -> bool:
    """관심 대주제(KDC 첫 자리)·세부주제(앞 두 자리)·키워드 중 하나라도 맞으면 True.
    관심 설정이 모두 비어 있으면 거르지 않는다(True).

    실시간 신착 감지에서만 쓴다 (LLM에 보내기 전 거르기). 재생 시나리오의 판단 경로(check)는 그대로다.
    """
    interests = interests or {}
    kdc = [str(c) for c in interests.get("kdc", []) if str(c)]
    dtl_kdc = [str(c) for c in interests.get("dtl_kdc", []) if str(c)]
    keywords = [k for k in interests.get("keywords", []) if k]
    if not (kdc or dtl_kdc or keywords):
        return True
    class_no = str(book.get("class_no") or "").strip()
    if class_no and any(class_no.startswith(code) for code in kdc + dtl_kdc):
        return True
    text = " ".join(str(book.get(k) or "") for k in ("bookname", "description", "class_nm"))
    return any(keyword in text for keyword in keywords)


def check(event: Event, profile: dict) -> Verdict | None:
    """침묵해야 하면 Verdict, LLM 판단으로 넘길 이벤트면 None."""
    isbn = event.isbn13
    book = event.payload.get("book", {})
    title = book.get("bookname") or isbn

    # 1. 이미 해결된 건
    if event.type == "due_soon" and isbn not in _isbns(profile, "loans"):
        return Verdict("silent", "already_returned", f"'{title}'은 이미 반납해서 기한 알림이 필요 없음")
    if event.type == "wishlist_available":
        if isbn not in _isbns(profile, "wishlist"):
            return Verdict("silent", "not_in_wishlist", f"'{title}'은 더 이상 찜한 책이 아님")
        if isbn in _isbns(profile, "loans"):
            return Verdict("silent", "already_borrowed", f"'{title}'은 이미 대출 중")

    if event.type in OWN_ACTIVITY:
        return None  # 사용자 자신의 대출·독서 기록은 아래 추천용 규칙을 적용하지 않음

    # 2. 이미 읽은 책
    if isbn in _isbns(profile, "read_books"):
        return Verdict("silent", "already_read", f"'{title}'은 이미 읽은 책")

    # 3. 제외 조건
    excluded = _excluded(book, profile.get("exclude", {}))
    if excluded:
        return Verdict("silent", "excluded", f"'{title}'은 {excluded}에 해당")

    # 4. 사용자가 이 책을 '관심 없음'으로 거절함 (행동만 거절한 경우는 계속 알림)
    if history_store.book_dismissed(event.user_id, isbn):
        return Verdict("silent", "rejected_before", f"'{title}'은 전에 관심 없음으로 거절함")

    # 5. 알림 반복 한도
    limit = REPEAT_LIMIT.get(event.type)
    if limit is not None:
        count = history_store.notification_count(event.user_id, isbn)
        if count >= limit:
            return Verdict("silent", "repeat_limit", f"'{title}'은 이미 {count}번 알림 (한도 {limit}번)")

    # 6. 알림 강도 '조용'이면 인기 순위 변화는 알리지 않음
    if event.type == "popularity_change" and profile.get("alert_level") == "quiet":
        return Verdict("silent", "quiet_mode", "알림 강도가 '조용'이라 인기 순위 변화는 알리지 않음")

    return None


def apply(event: Event, profile: dict) -> Verdict | None:
    """check() 결과가 침묵이면 판단 기록에 남기고 돌려준다. 통과면 None (LLM 판단 대상)."""
    verdict = check(event, profile)
    if verdict is not None:
        history_store.record_decision(
            event.user_id, event.type, verdict.decision, verdict.reason,
            event_id=event.event_id, isbn13=event.isbn13, lib_code=event.lib_code,
            detail={"stage": "prefilter", "rule": verdict.rule},
        )
    return verdict


def make_handler(next_handler: Callable[[Event], object]) -> Callable[[Event], object]:
    """처리 흐름(replay.process)에 끼우는 처리기. 침묵이면 기록하고 끝, 통과면 next_handler로 넘긴다.
    프로필은 이벤트마다 새로 읽는다 (처리 도중 찜한 책·읽은 책이 바뀔 수 있음)."""
    def handler(event: Event) -> object:
        profile = profile_store.load_profile(event.user_id) or {}
        verdict = apply(event, profile)
        if verdict is not None:
            print(f"  [{event.type}] 침묵 ({verdict.rule}): {verdict.reason}")
            return verdict
        return next_handler(event)
    return handler
