"""Step 4-1 개인화 비교: 설정 1개만 바꾸고 같은 이벤트를 다시 판단해 결과를 비교한다.

data/events/demo_basic.json의 이벤트 7건을 아래 네 경우로 각각 재생한다 (처리 흐름은 재생기와 같음:
replay.process → 사전 필터 → 에이전트 판단).
  기준  data/profiles/demo.json 그대로
  (가)  관심 주제에서 사회과학(KDC 3) 제거. 화면(settings._apply_prefs)과 같이 그 아래 세부 주제(31, 32)도 함께 지움
  (나)  알림 강도 normal → active
  (다)  제외 키워드에 '자본주의' 추가

경우마다 새 임시 DB 스키마(compare_xxxxxxxx)를 만들어 그 안에만 프로필·판단 기록을 쓰고, 끝나면(실패해도) 지운다.
실제 데이터(public 스키마)의 demo 프로필과 판단 기록은 읽지도 쓰지도 않는다.
(실제 모델 실행일 때만 public의 도서관 목록을 임시 스키마로 복사한다. 빈 목록 때문에 자동 갱신 호출이 돌지 않게)

결과는 이벤트별 '기준 판단 → 바뀐 판단'과 이유를 마크다운 표와 JSON으로 --out 폴더(기본 logs/)에 저장한다.

실행:
  uv run python scripts/compare_personalization.py          # 실제 모델(LLM_MODEL). OpenAI·정보나루 호출, LangSmith는 .env 설정대로
  uv run python scripts/compare_personalization.py --fake   # GenericFakeChatModel, 외부 호출 0번
  uv run python scripts/compare_personalization.py --fake --out logs/tmp

--fake의 가짜 모델은 설정과 상관없이 이벤트 종류마다 정해진 답을 낸다. 그래서 --fake 결과의 차이는 사전 필터와
알림 강도 규칙(코드)에서만 생기며, 모델이 설정을 보고 판단을 바꾸는지(개인화)는 보여 주지 않는다.
"""

import argparse
import copy
import json
import os
import sys
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

SCENARIO = ROOT / "data" / "events" / "demo_basic.json"
BASE_PROFILE = ROOT / "data" / "profiles" / "demo.json"
DEFAULT_OUT = ROOT / "logs"
USER = "demo"
SCHEMA_ENV = "NEXTBOOK_DB_SCHEMA"
SCHEMA_PREFIX = "compare_"

LABELS = {"act": "개입", "digest": "묶음", "hold": "보류", "silent": "침묵", None: "기록 없음"}

FAKE_NOTE = ("가짜 모델(GenericFakeChatModel) 실행 결과입니다. 가짜 모델은 설정과 상관없이 이벤트 종류마다 정해진 답을 "
             "내므로, 판단 차이는 사전 필터와 알림 강도 규칙(코드)에서만 생긴 것입니다. "
             "모델이 바뀐 설정을 보고 판단을 바꾸는지(개인화)는 이 결과로 확인되지 않습니다. 실제 모델로 다시 실행해야 합니다.")
REAL_NOTE = ("실제 모델 실행 결과입니다. 모델의 판단은 실행마다 달라질 수 있으므로, 한 번의 차이가 설정 때문인지는 "
             "같은 경우를 여러 번 돌려 보고 판단하세요.")


# ---------------------------------------------------------------- 설정 바꾸기 (경우마다 정확히 1개)


def remove_interest_topic(profile: dict, code: str = "3") -> dict:
    """(가) 관심 대주제를 뺀다. 화면(settings._apply_prefs)처럼 그 대주제에 속한 관심 세부 주제도 지운다."""
    interests = profile["interests"]
    interests["kdc"] = [c for c in interests.get("kdc", []) if str(c) != code]
    interests["dtl_kdc"] = [c for c in interests.get("dtl_kdc", []) if str(c)[:1] != code]
    return profile


def set_alert_active(profile: dict) -> dict:
    """(나) 알림 강도 normal → active."""
    assert profile["alert_level"] == "normal", f"기준 알림 강도가 normal이 아님: {profile['alert_level']}"
    profile["alert_level"] = "active"
    return profile


def add_exclude_keyword(profile: dict, keyword: str = "자본주의") -> dict:
    """(다) 제외 키워드 추가."""
    keywords = profile["exclude"].setdefault("keywords", [])
    assert keyword not in keywords, f"기준 설정에 이미 제외 키워드 '{keyword}'가 있음"
    keywords.append(keyword)
    return profile


# (id, 제목, 바꾸는 함수, 바뀌어야 하는 설정 경로)
VARIANTS = [
    ("no_social_science", "(가) 관심 주제에서 사회과학(KDC 3) 제거 (세부 주제 31·32도 함께)",
     remove_interest_topic, ("interests.kdc", "interests.dtl_kdc")),
    ("alert_active", "(나) 알림 강도 normal → active", set_alert_active, ("alert_level",)),
    ("exclude_capitalism", "(다) 제외 키워드에 '자본주의' 추가", add_exclude_keyword, ("exclude.keywords",)),
]


def load_base_profile() -> dict:
    return json.loads(BASE_PROFILE.read_text(encoding="utf-8"))


def make_variant(base: dict, change) -> dict:
    return change(copy.deepcopy(base))


def diff_paths(a, b, prefix: str = "") -> list[str]:
    """두 값이 다른 곳의 경로 목록 (dict는 키마다 내려가고, 그 밖의 값은 통째로 비교)."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            path = f"{prefix}.{key}" if prefix else key
            if key not in a or key not in b:
                out.append(path)
            else:
                out.extend(diff_paths(a[key], b[key], path))
        return out
    return [] if a == b else [prefix]


def get_path(profile: dict, path: str):
    value = profile
    for key in path.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


# ---------------------------------------------------------------- 가짜 모델 (--fake)

# 이벤트 종류마다 정해진 답. 프로필(설정)은 보지 않는다.
FAKE_ANSWERS = {
    "new_arrival": ("act", False),
    "wishlist_available": ("act", True),
    "due_soon": ("act", True),
    "popularity_change": ("act", False),
    "finished_reading": ("act", False),
}


def _event_type(inputs: dict) -> str:
    content = inputs["messages"][-1]["content"]
    body = content.split("```json", 1)[1].rsplit("```", 1)[0]
    return json.loads(body)["type"]


class FakeJudgeAgent:
    """진짜 판단 에이전트(create_deep_agent)에 GenericFakeChatModel을 넣어 돌린다.
    get_user_profile을 부른 뒤 이벤트 종류별로 정해진 Judgment를 낸다. 도구가 돌려준 프로필을 모아 둔다."""

    def __init__(self):
        self.seen_profiles: list[dict] = []
        self._seq = 0

    def _id(self) -> str:
        self._seq += 1
        return f"fake{self._seq}"

    def invoke(self, inputs, config=None):
        from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
        from langchain_core.messages import AIMessage, ToolMessage

        from nextbook import judge

        class FakeToolModel(GenericFakeChatModel):
            def bind_tools(self, tools, **kw):
                return self

        event_type = _event_type(inputs)
        decision, urgent = FAKE_ANSWERS[event_type]
        model = FakeToolModel(messages=iter([
            AIMessage(content="", tool_calls=[{"name": "get_user_profile", "args": {"user_id": USER},
                                               "id": self._id()}]),
            AIMessage(content="", tool_calls=[{"name": "Judgment", "id": self._id(), "args": {
                "decision": decision, "urgent": urgent,
                "reason": f"[가짜 모델 고정 답] {event_type} 이벤트는 설정과 상관없이 {decision}",
                "evidence": ["가짜 모델: 근거를 확인하지 않음"]}}]),
        ]))
        result = judge.build_judge_agent(model=model).invoke(inputs, config=config)
        for m in result["messages"]:
            if isinstance(m, ToolMessage) and m.name == "get_user_profile":
                self.seen_profiles.append(json.loads(m.content))
        return result


def _fake_book_detail(scenario_books: dict):
    def book_detail(isbn13):
        book = scenario_books.get(isbn13) or {}
        return {k: book.get(k, "") for k in ("bookname", "authors", "publisher", "class_no", "class_nm")}
    return book_detail


def _fake_book_exists(lib_code, isbn13):
    return {"lib_code": lib_code, "isbn13": isbn13, "has_book": True, "loan_available": True}


def _fake_nearby(isbn13, lat, lon, radius):
    return {"isbn13": isbn13, "holding": []}


def _no_http(url, *args, **kwargs):
    raise RuntimeError(f"--fake 실행에서 외부 호출 금지: {url}")


@contextmanager
def offline(events: list[dict]):
    """--fake: 정보나루는 가짜 함수, requests는 막는다."""
    import requests

    from nextbook import library_api, nearby

    books = {e["payload"].get("book", {}).get("isbn13"): e["payload"].get("book", {}) for e in events}
    with ExitStack() as stack:
        for target, name, value in (
            (library_api, "DATA4LIBRARY_API_KEY", ""), (library_api, "MODE", "cache"),
            (library_api, "book_exists", _fake_book_exists), (library_api, "book_detail", _fake_book_detail(books)),
            (nearby, "find_nearby_available", _fake_nearby),
            (requests, "get", _no_http), (requests, "post", _no_http),
        ):
            stack.enter_context(mock.patch.object(target, name, value))
        yield


# ---------------------------------------------------------------- 임시 스키마에서 한 경우 재생


def schema_exists(name: str) -> bool:
    from nextbook import db
    with _schema_env(None), db.connect() as conn:
        return conn.execute("SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
                            (name,)).fetchone() is not None


@contextmanager
def _schema_env(schema: str | None):
    """NEXTBOOK_DB_SCHEMA를 잠깐 바꾸고 원래 값으로 되돌린다."""
    old = os.environ.get(SCHEMA_ENV)
    if schema is None:
        os.environ.pop(SCHEMA_ENV, None)
    else:
        os.environ[SCHEMA_ENV] = schema
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(SCHEMA_ENV, None)
        else:
            os.environ[SCHEMA_ENV] = old


@contextmanager
def temp_schema():
    """새 임시 스키마를 만들어 그 안에서만 DB를 쓰고, 끝나면(예외가 나도) 지운다."""
    from nextbook import db

    name = f"{SCHEMA_PREFIX}{uuid.uuid4().hex[:8]}"
    try:
        with _schema_env(name):
            db.migrate()
            yield name
    finally:
        with _schema_env(None), db.connect() as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')


def _row_summary(row: dict | None) -> dict:
    if row is None:
        return {"decision": None, "stage": None, "rule": None, "reason": None}
    d = row["detail"] or {}
    out = {"decision": row["decision"], "stage": d.get("stage"), "rule": d.get("rule"), "reason": row["reason"]}
    if d.get("stage") == "agent":
        out |= {"agent_decision": d.get("agent_decision"), "urgent": d.get("urgent"),
                "alert_level": d.get("alert_level"), "tools_called": d.get("tools_called"),
                "proposed_action": d.get("proposed_action"), "model": d.get("model"),
                "langsmith_run_id": d.get("langsmith_run_id")}
    return out


def run_case(profile: dict, events: list[dict], agent=None, copy_libraries: bool = False) -> dict:
    """임시 스키마 하나에서 프로필을 저장하고 이벤트를 모두 재생한다. agent가 None이면 실제 모델."""
    from nextbook import history_store, judge, library_store, prefilter, profile_store, replay

    with temp_schema() as schema:
        if copy_libraries:
            try:
                library_store.copy_from("public")
            except Exception as e:  # public에 도서관 목록이 없으면 처음 쓸 때 자동 갱신으로 채워짐
                print(f"  (도서관 목록 복사 실패, 자동 갱신에 맡김: {type(e).__name__}: {e})")
        profile_store.save_profile(profile)
        report = replay.process(events, prefilter.make_handler(judge.make_handler(agent)))
        rows = history_store.recent_decisions(USER, limit=1000)
        saved_profile = profile_store.load_profile(USER)
    by_event = {}
    for row in sorted(rows, key=lambda r: r["id"]):
        by_event[row["event_id"]] = _row_summary(row)  # 같은 이벤트가 여러 번이면 마지막 기록
    return {"schema": schema, "report": {"handled": report.handled, "skipped": report.skipped,
                                         "rejected": report.rejected},
            "profile_matches": saved_profile == profile, "decisions": by_event}


# ---------------------------------------------------------------- 비교와 저장


def _label(rec: dict) -> str:
    text = LABELS.get(rec.get("decision"), rec.get("decision"))
    if rec.get("stage") == "prefilter":
        return f"{text} (사전 필터 {rec.get('rule')})"
    if rec.get("stage") == "agent":
        return f"{text} (에이전트 {rec.get('agent_decision')}, 강도 {rec.get('alert_level')})"
    return text


def change_cause(base: dict, new: dict) -> str:
    """판단이 어디서 달라졌는지 (코드 규칙 / 모델)."""
    if base.get("decision") == new.get("decision") and base.get("stage") == new.get("stage"):
        return "같음"
    if base.get("stage") != new.get("stage") or base.get("rule") != new.get("rule"):
        return "사전 필터(코드)"
    if base.get("agent_decision") != new.get("agent_decision"):
        return "에이전트 판단(모델)"
    if base.get("urgent") != new.get("urgent"):
        return "에이전트 판단(모델, 급함 여부)"
    return "알림 강도 규칙(코드)"


def compare(events: list[dict], base: dict, new: dict) -> list[dict]:
    rows = []
    for e in sorted(events, key=lambda x: x["occurred_at"]):
        eid = e["event_id"]
        b, n = base.get(eid, _row_summary(None)), new.get(eid, _row_summary(None))
        rows.append({"event_id": eid, "type": e["type"], "title": e["payload"].get("book", {}).get("bookname", ""),
                     "base": b, "changed": n, "base_label": _label(b), "changed_label": _label(n),
                     "differs": b.get("decision") != n.get("decision") or b.get("stage") != n.get("stage"),
                     "cause": change_cause(b, n)})
    return rows


def _cell(text) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def to_markdown(result: dict) -> str:
    fake = result["mode"] == "fake"
    lines = [f"# 개인화 비교 ({'가짜 모델' if fake else '실제 모델'})", "",
             f"- 만든 시각: {result['generated_at']}",
             f"- 모델: {result['model']}",
             f"- 시나리오: `{result['scenario']}` (이벤트 {len(result['events'])}건)",
             f"- 기준 설정: `{result['base_profile']}`",
             "- 경우마다 새 임시 DB 스키마에서 재생하고 끝난 뒤 지움 (실제 demo 프로필·판단 기록은 쓰지 않음)", "",
             f"> {'**주의** ' if fake else ''}{result['note']}", "",
             "## 기준 판단", "", "| 이벤트 | 책 | 판단 | 이유 |", "|---|---|---|---|"]
    for e in result["events"]:
        rec = result["baseline"]["decisions"].get(e["event_id"], _row_summary(None))
        lines.append(f"| {_cell(e['type'])} | {_cell(e['title'])} | {_cell(_label(rec))} | {_cell(rec.get('reason'))} |")
    for v in result["variants"]:
        changed = [r for r in v["comparison"] if r["differs"]]
        lines += ["", f"## {v['title']}", "",
                  f"- 바꾼 설정: " + ", ".join(f"`{p}` {json.dumps(v['before'][p], ensure_ascii=False)} → "
                                             f"{json.dumps(v['after'][p], ensure_ascii=False)}" for p in v["changed_paths"]),
                  f"- 판단이 달라진 이벤트: {len(changed)}건 / {len(v['comparison'])}건"]
        if fake and not changed:
            lines.append("- 가짜 모델은 설정을 보지 않으므로 이 경우 차이가 없는 것은 개인화 여부와 무관함")
        lines += ["", "| 이벤트 | 책 | 기준 판단 → 바뀐 판단 | 달라진 곳 | 기준 이유 | 바뀐 이유 |", "|---|---|---|---|---|---|"]
        for r in v["comparison"]:
            arrow = f"{r['base_label']} → {r['changed_label']}" if r["differs"] else f"{r['base_label']} (같음)"
            cause = r["cause"] if r["differs"] else "-"
            lines.append(f"| {_cell(r['type'])} | {_cell(r['title'])} | {_cell(arrow)} | {_cell(cause)} "
                         f"| {_cell(r['base'].get('reason'))} | {_cell(r['changed'].get('reason'))} |")
    return "\n".join(lines) + "\n"


def run(fake: bool, out_dir: Path) -> tuple[dict, Path, Path]:
    """네 경우를 재생하고 결과를 저장한다. (결과, 마크다운 경로, JSON 경로)를 돌려준다."""
    from nextbook import replay
    from nextbook.config import LLM_MODEL

    events = replay.load_scenario(SCENARIO)
    base_profile = load_base_profile()
    variants = []
    for vid, title, change, expected_paths in VARIANTS:
        profile = make_variant(base_profile, change)
        paths = diff_paths(base_profile, profile)
        top = sorted({p.split(".")[0] for p in paths})
        if len(top) != 1 or sorted(paths) != sorted(expected_paths):
            raise AssertionError(f"{vid}: 설정이 정확히 1개만 바뀌지 않음 {paths}")
        variants.append((vid, title, profile, paths))

    cases = [("baseline", "기준 설정 (demo.json)", base_profile, [])] + variants
    raw_results = {}
    seen: dict[str, list[dict]] = {}
    with (offline(events) if fake else ExitStack()):
        for vid, title, profile, _ in cases:
            print(f"\n== {title}")
            agent = FakeJudgeAgent() if fake else None
            res = run_case(profile, events, agent=agent, copy_libraries=not fake)
            res["schema_dropped"] = not schema_exists(res["schema"])
            if fake:
                seen[vid] = agent.seen_profiles
                res["agent_saw_saved_profile"] = all(p == profile for p in agent.seen_profiles)
            raw_results[vid] = res

    result = {
        "mode": "fake" if fake else "real",
        "model": "GenericFakeChatModel (이벤트 종류별 고정 답)" if fake else LLM_MODEL,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "scenario": str(SCENARIO.relative_to(ROOT)).replace("\\", "/"),
        "base_profile": str(BASE_PROFILE.relative_to(ROOT)).replace("\\", "/"),
        "note": FAKE_NOTE if fake else REAL_NOTE,
        # 모델의 개인화가 확인됐는지: 가짜 모델은 확인할 수 없음(false), 실제 모델은 사람이 결과를 보고 판단(null)
        "model_personalization_verified": False if fake else None,
        "events": [{"event_id": e["event_id"], "type": e["type"],
                    "title": e["payload"].get("book", {}).get("bookname", "")}
                   for e in sorted(events, key=lambda x: x["occurred_at"])],
        "baseline": raw_results["baseline"],
        "variants": [],
    }
    for vid, title, profile, paths in variants:
        res = raw_results[vid]
        result["variants"].append({
            "id": vid, "title": title, "changed_paths": paths,
            "before": {p: get_path(base_profile, p) for p in paths},
            "after": {p: get_path(profile, p) for p in paths},
            **res,
            "comparison": compare(events, raw_results["baseline"]["decisions"], res["decisions"]),
        })

    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stem = f"compare_personalization_{result['mode']}_{stamp}"
    md_path, json_path = out_dir / f"{stem}.md", out_dir / f"{stem}.json"
    md_path.write_text(to_markdown(result), encoding="utf-8")
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    result["_seen_profiles"] = seen  # 검사용 (파일에는 쓰지 않음)
    return result, md_path, json_path


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="설정 1개만 바꾸고 같은 이벤트를 다시 판단해 비교 (Step 4-1)")
    parser.add_argument("--fake", action="store_true",
                        help="실제 모델 대신 GenericFakeChatModel (외부 호출 없음, 개인화 확인용 아님)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="결과 저장 폴더 (기본 logs/)")
    args = parser.parse_args(argv)

    if args.fake:
        os.environ["LANGSMITH_TRACING"] = "false"  # 가짜 모델 실행은 추적에 남기지 않음
    result, md_path, json_path = run(args.fake, args.out)

    print("\n== 요약")
    for v in result["variants"]:
        n = sum(r["differs"] for r in v["comparison"])
        print(f"  {v['title']}: 판단이 달라진 이벤트 {n}건")
        for r in v["comparison"]:
            if r["differs"]:
                print(f"    - {r['title']}: {r['base_label']} → {r['changed_label']} [{r['cause']}]")
    print(f"\n{result['note']}")
    print(f"저장: {md_path}\n      {json_path}")
    return result, md_path, json_path


if __name__ == "__main__":
    main()
