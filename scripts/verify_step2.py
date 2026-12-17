"""Step 2-6 완료 확인: 이벤트 5종이 실제 LLM에서 의도대로 판단되고, LangSmith에서 근거를 확인할 수 있는지 검사한다.

check_*.py와 달리 실제 모델(LLM_MODEL)과 LangSmith를 쓴다 (OPENAI_API_KEY, LANGSMITH_API_KEY 필요, 호출 비용 발생).
임시 DB 스키마에서만 쓰고 끝나면 지운다. 정보나루 키가 없으면 도서 상세·대출 조회 도구는 실패를 돌려준다.
실행: uv run python scripts/verify_step2.py
"""

import os
import sys
import time
import uuid
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.stdout.reconfigure(errors="replace")

SCHEMA = f"verify_{uuid.uuid4().hex[:8]}"
os.environ["NEXTBOOK_DB_SCHEMA"] = SCHEMA

from nextbook import db, history_store as hs, judge, prefilter, profile_store as ps, replay  # noqa: E402
from nextbook.config import LLM_MODEL, tracing_enabled  # noqa: E402

LIB = "111"
AI_BOOK = {"isbn13": "9791100000001", "bookname": "실무로 배우는 데이터 분석과 인공지능", "authors": "김데이터",
           "class_no": "004.73", "description": "파이썬으로 데이터를 다루고 머신러닝 모델을 만드는 입문서"}
NOVEL = {"isbn13": "9791100000002", "bookname": "봄날의 정원", "authors": "이소설",
         "class_no": "813.7", "description": "작은 마을의 사계절을 그린 장편소설"}
WISH = {"isbn13": "9791100000003", "bookname": "통계의 힘", "class_no": "310"}
LOAN = {"isbn13": "9791100000004", "bookname": "데이터 과학 입문", "class_no": "005"}
READ = {"isbn13": "9791100000005", "bookname": "이미 읽은 데이터 책", "class_no": "004"}
POPULAR = {"isbn13": "9791100000006", "bookname": "생성형 AI 시대의 일하는 법", "class_no": "325",
           "description": "생성형 인공지능을 업무에 활용하는 방법"}
FINISHED = {"isbn13": "9791100000007", "bookname": "처음 만나는 머신러닝", "class_no": "004.73"}

# (설명, 이벤트 종류, 책, 추가 payload, 의도한 최종 결정들, 단계)
CASES = [
    ("신착: 관심 키워드와 맞는 AI 책", "new_arrival", AI_BOOK, {}, {"digest"}, "agent"),
    ("신착: 관심 밖 장편소설", "new_arrival", NOVEL, {}, {"silent"}, "agent"),
    ("신착: 이미 읽은 책", "new_arrival", READ, {}, {"silent"}, "prefilter"),
    ("찜한 책 대출 가능", "wishlist_available", WISH, {"loan_available": True}, {"act"}, "agent"),
    ("반납 기한 D-3", "due_soon", LOAN, {"due_date": "2026-12-18", "days_left": 3}, {"act"}, "agent"),
    ("인기 순위 급상승 (관심 주제)", "popularity_change", POPULAR,
     {"rank": 3, "previous_rank": 41, "basis": "2026-12 인기대출"}, {"act", "digest"}, "agent"),
    ("다 읽음 (관심 키워드로 이어짐)", "finished_reading", FINISHED, {"finished_on": "2026-12-15"}, {"digest"}, "agent"),
]
LABELS = judge.LABELS


def events() -> list[dict]:
    out = []
    for i, (_, event_type, book, extra, _, _) in enumerate(CASES, start=1):
        payload = {"book": book} | extra
        if event_type != "popularity_change":
            payload["lib_code"] = LIB
        out.append({"event_id": f"verify{i}", "user_id": "sample", "type": event_type,
                    "occurred_at": f"2026-12-15T09:{i:02d}:00+09:00", "source": "replay", "payload": payload})
    return out


def child_tool_names(client, run_id: str) -> list[str] | None:
    """LangSmith에 기록된 실행에서 도구 호출 이름을 모은다. 아직 안 올라왔으면 None."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            run = client.read_run(run_id, load_child_runs=True)
        except Exception:
            return None
    names = []

    def walk(r):
        if r.run_type == "tool":
            names.append(r.name)
        for c in r.child_runs or []:
            walk(c)

    walk(run)
    return names


def main() -> None:
    print(f"모델: {LLM_MODEL} / LangSmith 추적: {'켜짐' if tracing_enabled() else '꺼짐'}")
    db.migrate()
    ps.save_profile({**ps.load_profile("sample"),
                     "libraries": [{"lib_code": LIB, "lib_name": "중앙도서관", "priority": 1}],
                     "read_books": [{"isbn13": READ["isbn13"], "title": READ["bookname"]}],
                     "wishlist": [{"isbn13": WISH["isbn13"], "title": WISH["bookname"]}],
                     "loans": [{"isbn13": LOAN["isbn13"], "title": LOAN["bookname"], "lib_code": LIB,
                                "due_date": "2026-12-18"}]})

    report = replay.process(events(), prefilter.make_handler(judge.make_handler()))
    rows = {r["event_id"]: r for r in hs.recent_decisions("sample")}

    print("\n| # | 이벤트 | 의도 | 결과 | 단계 | 일치 |")
    print("|---|---|---|---|---|---|")
    failures = []
    for i, (name, _, _, _, expected, stage) in enumerate(CASES, start=1):
        row = rows.get(f"verify{i}")
        got = row["decision"] if row else None
        got_stage = row["detail"].get("stage") if row else None
        ok = got in expected and got_stage == stage
        if not ok:
            failures.append(name)
        print(f"| {i} | {name} | {'/'.join(LABELS[e] for e in expected)} | {LABELS.get(got, got)} "
              f"| {got_stage} | {'O' if ok else 'X'} |")
    print(f"\n{report.summary()}")

    # 근거 기록: 에이전트 판단은 이유·확인한 사실·도구 호출이 있어야 함
    for i, (name, *_, stage) in enumerate(CASES, start=1):
        row = rows.get(f"verify{i}")
        if row and stage == "agent":
            d = row["detail"]
            if not (row["reason"] and d.get("evidence") and d.get("tools_called")):
                failures.append(f"{name}: 근거 기록 부족")

    # LangSmith: 실행이 올라왔고 도구 호출이 보이는지
    if tracing_enabled():
        from langsmith import Client
        client = Client()
        agent_rows = [r for r in rows.values() if r["detail"].get("stage") == "agent"]
        pending = {r["detail"]["langsmith_run_id"]: r for r in agent_rows}
        event_of = {run_id: r["event_id"] for run_id, r in pending.items()}
        found: dict[str, list[str]] = {}
        for _ in range(12):  # 업로드는 비동기라 최대 1분 기다림
            for run_id in list(pending):
                names = child_tool_names(client, run_id)
                if names:
                    found[run_id] = names
                    pending.pop(run_id)
            if not pending:
                break
            time.sleep(5)
        print(f"\nLangSmith: 에이전트 판단 {len(agent_rows)}건 중 {len(found)}건 확인 ({client.api_url})")
        for run_id, names in found.items():
            print(f"  {event_of[run_id]} {run_id}: 도구 {names}")
        if pending:
            failures.append(f"LangSmith에서 찾지 못한 실행 {len(pending)}건")
    else:
        failures.append("LangSmith 추적이 꺼져 있음")

    print("\n판단 근거 예시")
    for i in (1, 4, 5):
        row = rows.get(f"verify{i}")
        if row:
            print(f"  [{CASES[i - 1][0]}] {row['reason']}")
            for e in row["detail"].get("evidence", []):
                print(f"      - {e}")

    if failures:
        print("\n불일치:", *failures, sep="\n  ")
        sys.exit(1)
    print("\n모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        with db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
