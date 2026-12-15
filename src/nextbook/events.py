"""이벤트 형식과 검증.

실시간 감지기(detectors.py)와 재생기(replay.py)가 만드는 이벤트는 모두 이 형식을 따른다.
그래서 '실시간 연동'과 '로컬 이벤트 재생'이 같은 처리 흐름을 거친다.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
SOURCES = ("live", "replay")

BOOK_FIELDS = ("isbn13", "bookname")  # 책 정보에 꼭 있어야 하는 필드

# 타입별 payload 필수 필드. "book"은 책 정보 객체(BOOK_FIELDS 포함).
EVENT_TYPES: dict[str, tuple[str, ...]] = {
    "new_arrival": ("lib_code", "book"),
    "wishlist_available": ("lib_code", "book", "loan_available"),
    "due_soon": ("lib_code", "book", "due_date", "days_left"),
    "popularity_change": ("book", "rank", "previous_rank", "basis"),
    "finished_reading": ("book", "finished_on"),
}


class EventError(ValueError):
    """이벤트 형식이 맞지 않을 때."""


@dataclass(frozen=True)
class Event:
    event_id: str
    user_id: str
    type: str
    occurred_at: str  # ISO 8601, 시간대 포함
    source: str
    payload: dict = field(default_factory=dict)

    @property
    def isbn13(self) -> str | None:
        return (self.payload.get("book") or {}).get("isbn13")

    @property
    def lib_code(self) -> str | None:
        return self.payload.get("lib_code")

    def to_dict(self) -> dict:
        return asdict(self)


def now_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def make_event_id(event_type: str, *parts: object) -> str:
    """같은 사건이면 같은 값이 되는 이벤트 ID. 예: new_arrival:111:9788900000000"""
    return ":".join([event_type, *(str(p) for p in parts if p is not None and p != "")])


def validate(data: dict) -> Event:
    """dict를 검사해 Event로 바꾼다. 문제가 있으면 EventError (이유 포함)."""
    for key in ("event_id", "user_id", "type", "occurred_at", "source", "payload"):
        if key not in data or data[key] in (None, ""):
            raise EventError(f"필드 없음: {key}")
    event_type = data["type"]
    if event_type not in EVENT_TYPES:
        raise EventError(f"알 수 없는 type: {event_type!r} (가능: {list(EVENT_TYPES)})")
    if data["source"] not in SOURCES:
        raise EventError(f"source는 {SOURCES} 중 하나: {data['source']!r}")
    try:
        occurred = datetime.fromisoformat(data["occurred_at"])
    except (TypeError, ValueError) as e:
        raise EventError(f"occurred_at이 ISO 8601 형식이 아님: {data['occurred_at']!r}") from e
    if occurred.tzinfo is None:
        raise EventError(f"occurred_at에 시간대가 없음: {data['occurred_at']!r}")

    payload = data["payload"]
    if not isinstance(payload, dict):
        raise EventError("payload는 객체여야 함")
    missing = [k for k in EVENT_TYPES[event_type] if k not in payload]
    if missing:
        raise EventError(f"{event_type} payload에 필드 없음: {missing}")
    book = payload["book"]
    if not isinstance(book, dict) or any(not book.get(k) for k in BOOK_FIELDS):
        raise EventError(f"book에 {BOOK_FIELDS}가 모두 있어야 함: {book}")

    return Event(
        event_id=str(data["event_id"]),
        user_id=str(data["user_id"]),
        type=event_type,
        occurred_at=data["occurred_at"],
        source=data["source"],
        payload=payload,
    )


def today_kst():
    """한국 시간 기준 오늘 날짜."""
    return datetime.now(KST).date()
