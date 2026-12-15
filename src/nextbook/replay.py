"""이벤트 처리 흐름과 시나리오 재생기.

process()는 실시간 감지기와 재생기가 함께 쓰는 처리 흐름이다.
  검증 → 이미 처리한 이벤트 건너뜀 → 처리기 호출 → 처리 완료 표시
CLI는 사전 필터(prefilter)를 거친 뒤 통과한 이벤트를 에이전트가 판단한다(judge). --no-llm이면 출력만 한다.

실행:
  uv run python -m nextbook.replay data/events/<시나리오>.json
  uv run python -m nextbook.replay data/events/<시나리오>.json --reset   # 처리 기록을 지우고 다시
  uv run python -m nextbook.replay data/events/<시나리오>.json --no-llm  # LLM 없이 사전 필터까지만
"""

import argparse
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

from nextbook import history_store, profile_store
from nextbook.events import Event, EventError, validate

Handler = Callable[[Event], object]


@dataclass
class ProcessReport:
    handled: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # 이미 처리한 이벤트
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (event_id 또는 순번, 이유)

    def summary(self) -> str:
        return (f"처리 {len(self.handled)}건, 중복 건너뜀 {len(self.skipped)}건, "
                f"형식 오류 {len(self.rejected)}건")


def print_handler(event: Event) -> None:
    """임시 처리기: 받은 이벤트를 한 줄로 출력한다."""
    book = event.payload.get("book", {})
    print(f"  [{event.type}] {event.occurred_at} {book.get('bookname')} ({event.isbn13})"
          f" lib={event.lib_code or '-'} id={event.event_id}")


def process(raw_events: Iterable[dict], handler: Handler = print_handler) -> ProcessReport:
    """이벤트를 검증해 시간 순서대로 처리기에 넘긴다. 실시간 감지기와 재생기가 함께 쓴다."""
    report = ProcessReport()
    valid: list[Event] = []
    known_users: dict[str, bool] = {}
    for i, raw in enumerate(raw_events, start=1):
        try:
            event = validate(raw)
            if event.user_id not in known_users:
                # 프로필이 DB에 없으면 초기 데이터 파일로 만든다. 둘 다 없으면 처리할 수 없다.
                known_users[event.user_id] = profile_store.load_profile(event.user_id) is not None
            if not known_users[event.user_id]:
                raise EventError(f"프로필 없음: {event.user_id}")
            valid.append(event)
        except EventError as e:
            report.rejected.append((str(raw.get("event_id") or f"#{i}"), str(e)))

    for event in sorted(valid, key=lambda e: datetime.fromisoformat(e.occurred_at)):
        if history_store.is_event_processed(event.user_id, event.event_id):
            report.skipped.append(event.event_id)
            continue
        handler(event)
        # 처리기가 예외 없이 끝난 뒤에만 완료로 표시한다 (실패한 이벤트는 다음에 다시 처리).
        history_store.mark_event_processed(event.user_id, event.event_id)
        report.handled.append(event.event_id)
    return report


def load_scenario(path: Path) -> list[dict]:
    """시나리오 파일을 읽는다. 이벤트 배열이나 {"events": [...]} 형태를 받는다."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    events = data.get("events") if isinstance(data, dict) else data
    if not isinstance(events, list):
        raise EventError(f"시나리오는 이벤트 배열이어야 함: {path}")
    return events


def reset_scenario(events: list[dict]) -> int:
    """시나리오에 있는 이벤트의 처리 기록을 지운다."""
    by_user: dict[str, list[str]] = {}
    for raw in events:
        if raw.get("user_id") and raw.get("event_id"):
            by_user.setdefault(raw["user_id"], []).append(raw["event_id"])
    return sum(history_store.reset_events(u, ids) for u, ids in by_user.items())


def replay(path: Path, handler: Handler = print_handler, reset: bool = False) -> ProcessReport:
    events = load_scenario(path)
    if reset:
        reset_scenario(events)
    return process(events, handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="이벤트 시나리오 재생")
    parser.add_argument("scenario", type=Path, help="data/events/ 아래 시나리오 JSON")
    parser.add_argument("--reset", action="store_true", help="처리 기록을 지우고 처음부터 다시 처리")
    parser.add_argument("--no-llm", action="store_true", help="에이전트 판단 없이 사전 필터 결과만 출력")
    args = parser.parse_args()

    print(f"재생: {args.scenario}{' (reset)' if args.reset else ''}")
    from nextbook import prefilter  # prefilter가 이 모듈을 쓰지 않도록 여기서 가져온다
    if args.no_llm:
        next_handler = print_handler
    else:
        from nextbook import judge
        next_handler = judge.make_handler()
    report = replay(args.scenario, handler=prefilter.make_handler(next_handler), reset=args.reset)
    for event_id, reason in report.rejected:
        print(f"  형식 오류 {event_id}: {reason}")
    print(report.summary())


if __name__ == "__main__":
    main()
