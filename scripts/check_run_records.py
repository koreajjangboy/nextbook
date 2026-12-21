"""Step 4-2 검사: 토큰 기록(judge.py)과 scripts/make_run_records.py (실행 기록 7종)를 확인한다.

1. 토큰: 판단 기록 detail.tokens = 모델 답변(AIMessage) usage_metadata의 합 {input, output, total}.
   usage_metadata가 없으면 null, 집계가 실패해도 null이고 판단 결과는 같음
2. --fake로 7종 생성: 기록마다 JSON·MD, README.md(기록 목록·토큰 합계 표). 필수 항목이 모두 있음.
   기록의 토큰 합계 = 단계 토큰의 합, README 전체 합계 = 기록 합계의 합
   (보류 시나리오는 검사용 임시 파일을 씀. data/events/demo_hold.json은 쓰지 않음)
   06 승인 → 실행 결과물 내용이 기록에 그대로, 07 같은 이벤트 건너뜀·repeat_limit·already_returned
3. 위치 좌표와 책표지 URL이 기록에 없음
4. 불일치: 의도와 다른 판단은 값을 고치지 않고 '불일치'로 표시하고 종료 코드 1. 보류 시나리오가 없을 때도 불일치·1
5. --fake 결과는 records/에 쓰지 않음 (--out records/는 거부, 기본은 logs/ 아래)
6. 임시 스키마가 모두 지워지고, public의 demo 데이터와 records/ 폴더가 그대로

LLM은 GenericFakeChatModel, 정보나루는 가짜 함수, requests는 막음, LangSmith 추적 끔 (외부 호출 0번).
실행: uv run python scripts/check_run_records.py
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(errors="replace")

os.environ["LANGSMITH_TRACING"] = "false"
ORIGINAL_SCHEMA_ENV = os.environ.pop("NEXTBOOK_DB_SCHEMA", None)  # public을 직접 보기 위해 비움 (끝나면 되돌림)

import compare_personalization as cp  # noqa: E402
import make_run_records as mr  # noqa: E402
import requests  # noqa: E402

from nextbook import db, replay  # noqa: E402

http_calls: list[str] = []
HOLD_FIXTURE_EVENT = "new_arrival:111525:9791171174461"  # 검사용: 가짜 모델이 hold로 답하게 하는 이벤트 하나
STEP_KEYS = ("label", "event", "decision", "reason", "evidence", "tools_called", "final_action", "model",
             "tokens", "langsmith_run_id", "decided_at")
RECORD_KEYS = ("format", "number", "title", "mode", "executed_at", "intended", "match", "checks", "models",
               "tokens_total", "langsmith_run_ids", "settings", "events", "steps")
PER_JUDGMENT = {"input": 360, "output": 55, "total": 415}  # make_run_records.FAKE_USAGE의 합


def counting_no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def snapshot() -> dict:
    """public 스키마의 demo 데이터, 임시 스키마 목록, records/ 폴더 상태."""
    assert "NEXTBOOK_DB_SCHEMA" not in os.environ
    with db.connect() as conn:
        profile = conn.execute("SELECT data, updated_at FROM public.profiles WHERE user_id = 'demo'").fetchone()
        counts = {}
        for table in ("decisions", "processed_events", "approvals", "availability_snapshots"):
            counts[table] = conn.execute(
                f"SELECT count(*) AS n, md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) AS h "
                f"FROM public.{table} t WHERE user_id = 'demo'").fetchone()
        schemas = [r["schema_name"] for r in conn.execute(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'compare\\_%'")]
    records = {}
    if mr.RECORDS_DIR.exists():
        records = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in mr.RECORDS_DIR.iterdir() if p.is_file()}
    return {"profile": profile, "counts": counts, "compare_schemas": sorted(schemas),
            "records_exists": mr.RECORDS_DIR.exists(), "records": records}


# ---------------------------------------------------------------- 1. 토큰


def _fake_judge_agent(with_usage: bool, bad_usage: bool = False):
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.messages import AIMessage

    from nextbook import judge

    class FakeToolModel(GenericFakeChatModel):
        def bind_tools(self, tools, **kw):
            return self

    def usage(i, o):
        return {"usage_metadata": {"input_tokens": i, "output_tokens": o, "total_tokens": i + o}} if with_usage else {}

    msgs = [
        AIMessage(content="", **usage(100, 10), tool_calls=[
            {"name": "get_user_profile", "args": {"user_id": "demo"}, "id": "t1"}]),
        AIMessage(content="", **usage(250, 30), tool_calls=[{"name": "Judgment", "id": "t2", "args": {
            "decision": "hold", "urgent": False, "reason": "토큰 검사", "evidence": ["사실 하나"]}}]),
    ]
    agent = judge.build_judge_agent(model=FakeToolModel(messages=iter(msgs)))
    if bad_usage:
        class Broken:  # 집계 중 오류가 나는 응답
            def invoke(self, inputs, config=None):
                result = agent.invoke(inputs, config=config)
                result["messages"] = [*result["messages"], BadMessage()]
                return result

        class BadMessage:
            type = "ai"
            usage_metadata = {"input_tokens": "숫자 아님"}
        return Broken()
    return agent


def check_tokens() -> None:
    from nextbook import history_store, judge, profile_store
    from nextbook.events import validate

    events = {e["event_id"]: e for e in replay.load_scenario(mr.BASIC_SCENARIO)}
    raw = events[HOLD_FIXTURE_EVENT]
    with cp.temp_schema():
        profile_store.save_profile(cp.load_base_profile())
        results = {}
        for name, agent in (("usage", _fake_judge_agent(True)), ("none", _fake_judge_agent(False)),
                            ("broken", _fake_judge_agent(True, bad_usage=True))):
            o = judge.judge(validate(raw), agent)
            row = next(r for r in history_store.recent_decisions("demo") if r["id"] == o.decision_id)
            results[name] = (o.decision, o.judgment.model_dump(), row["detail"])
    d = results["usage"][2]
    assert d["tokens"] == {"input": 350, "output": 40, "total": 390}, d["tokens"]
    assert results["none"][2]["tokens"] is None and "tokens" in results["none"][2]
    assert results["broken"][2]["tokens"] is None
    # 토큰이 있든 없든, 집계가 실패하든 판단 결과와 나머지 기록은 같다
    for name in ("none", "broken"):
        assert results[name][:2] == results["usage"][:2], name
        strip = lambda x: {k: v for k, v in x.items() if k not in ("tokens", "langsmith_run_id")}  # noqa: E731
        assert strip(results[name][2]) == strip(d), name
    # 도구 결과(ToolMessage)나 사람 메시지에 usage_metadata 비슷한 값이 있어도 세지 않음
    from langchain_core.messages import AIMessage, HumanMessage
    assert judge.token_usage([HumanMessage(content="x"), AIMessage(content="y")]) is None
    print("1. 토큰: usage_metadata 합 {input 350, output 40, total 390}, 없으면 null, 집계 실패도 null. "
          "판단 결과·나머지 기록은 같음")


# ---------------------------------------------------------------- 2~5. 실행 기록


def _hold_fixture(tmp: Path) -> Path:
    events = {e["event_id"]: e for e in replay.load_scenario(mr.BASIC_SCENARIO)}
    path = tmp / "hold_fixture.json"
    path.write_text(json.dumps({"description": "검사용 임시 시나리오", "events": [events[HOLD_FIXTURE_EVENT]]},
                               ensure_ascii=False), encoding="utf-8")
    return path


def _walk_keys(value, found: set) -> set:
    if isinstance(value, dict):
        for k, v in value.items():
            found.add(k)
            _walk_keys(v, found)
    elif isinstance(value, list):
        for v in value:
            _walk_keys(v, found)
    return found


def check_records(tmp: Path) -> None:
    out = tmp / "fake_run"
    fixture = _hold_fixture(tmp)
    code = mr.main(["--fake", "--out", str(out), "--hold-scenario", str(fixture)])
    assert code == 0, f"종료 코드 {code}"
    assert os.environ.get("NEXTBOOK_DB_SCHEMA") is None

    stems = [k[1] for k in mr.KINDS]
    files = sorted(p.name for p in out.iterdir())
    assert files == sorted([f"{s}.json" for s in stems] + [f"{s}.md" for s in stems] + ["README.md"]), files
    recs = {s: json.loads((out / f"{s}.json").read_text(encoding="utf-8")) for s in stems}
    for s, rec in recs.items():
        assert all(k in rec for k in RECORD_KEYS), (s, [k for k in RECORD_KEYS if k not in rec])
        assert rec["mode"] == "fake" and rec["match"] is True and rec["note"] == mr.FAKE_NOTE, s
        assert rec["steps"], s
        for st in rec["steps"]:
            assert all(k in st for k in STEP_KEYS), (s, [k for k in STEP_KEYS if k not in st])
            assert st["event"]["event_id"] and st["decided_at"] and st["reason"], (s, st["label"])
            if st["stage"] == "agent":
                assert st["model"] == mr.FAKE_MODEL and st["langsmith_run_id"], (s, st["label"])
                assert st["tools_called"] == ["get_user_profile", "get_history"], st["tools_called"]
                assert st["tokens"] == PER_JUDGMENT, (s, st["tokens"])
            else:
                assert st["tokens"] is None and st["model"] is None and st["langsmith_run_id"] is None
        s_ = rec["settings"]
        assert s_["alert_level"] and s_["libraries"] and s_["home_point"] == "구로디지털단지역", s
        md = (out / f"{s}.md").read_text(encoding="utf-8")
        for phrase in ("결과: 일치", "실행 시각", "모델:", "토큰", "LangSmith 실행 id", "입력 이벤트", "확인한 사실",
                       "호출한 도구", "최종 행동", "설정 요약", "**주의**"):
            assert phrase in md, (s, phrase)
        # 기록의 토큰 합계 = 단계 토큰의 합
        agent_steps = [st for st in rec["steps"] if st["stage"] == "agent"]
        expected = ({k: v * len(agent_steps) for k, v in PER_JUDGMENT.items()} if agent_steps else None)
        assert rec["tokens_total"] == expected, (s, rec["tokens_total"], expected)

    # 기록별 판단
    r = recs["01_intervene"]["steps"][0]
    assert r["decision"] == "act" and r["final_action"]["notification"] == "바로 알림"
    h = recs["02_hold"]
    assert h["scenario"] == str(fixture) and [st["decision"] for st in h["steps"]] == ["hold"]
    q = recs["03_silent_already_read"]["steps"][0]
    assert (q["decision"], q["stage"], q["rule"]) == ("silent", "prefilter", "already_read") and q["tools_called"] == []
    a1, a2 = recs["04_approval_rejected"]["steps"]
    assert a1["final_action"]["proposal"]["result"] == "pending"
    assert [(x["status"], x["reject_scope"]) for x in a1["final_action"]["approvals"]] == [("rejected", "action")]
    assert a2["final_action"]["proposal"]["result"] == "skipped" and a2["final_action"]["approvals"] == []
    assert a2["final_action"]["code_check"]["status"] == "skipped"
    assert [c["item"] for c in recs["04_approval_rejected"]["checks"]][-2:] == [
        "재판단 뒤 같은 행동의 새 승인 요청", "코드 확인: 거절한 행동을 다시 제안"]
    b, n = recs["05_settings_rejudge"]["steps"]
    assert (b["decision"], n["decision"], n["rule"]) == ("digest", "silent", "excluded")
    sc = recs["05_settings_rejudge"]["settings_change"]
    assert sc["paths"] == ["exclude.keywords"] and sc["after"]["exclude.keywords"] == ["수험서", "자본주의"]
    assert sc["cause"] == "사전 필터(코드)"
    (ap,) = recs["06_approval_executed"]["steps"]
    fa = ap["final_action"]
    assert fa["proposal"]["result"] == "pending" and [x["status"] for x in fa["approvals"]] == ["approved"]
    ex = fa["executed"]
    assert ex["action"] == "kakao_message" and ex["executed_at"] and "UML 분석 설계 실무" in ex["content"], ex
    assert ex["content"] in (out / "06_approval_executed.md").read_text(encoding="utf-8")
    assert "\\" not in ex["output"], ex["output"]
    d = recs["07_duplicate_resolved"]
    assert [(st["decision"], st["stage"], st["rule"]) for st in d["steps"]] == [
        ("digest", "agent", None), ("silent", "prefilter", "repeat_limit"), ("silent", "prefilter", "already_returned")]
    assert d["checks"][1]["actual"] == "건너뜀 1건, 새 판단 0건", d["checks"][1]
    print("   승인 → 실행(카톡 알림 결과물 내용이 기록에 그대로) / 중복·해결: 묶음 → 같은 이벤트 건너뜀 → "
          "repeat_limit 침묵 → 반납 뒤 already_returned 침묵")
    print("2. --fake 7종 생성: JSON·MD 7쌍 + README.md, 필수 항목 있음 / 개입·보류·침묵(already_read)·"
          "승인 요청 → 거절(action) → 재제안 skipped·코드 확인 skipped·설정 변경(묶음 → excluded 침묵)")

    # README: 목록과 토큰 합계
    readme = (out / "README.md").read_text(encoding="utf-8")
    for s in stems:
        assert f"[{s}.md]({s}.md)" in readme, s
    n_agent = sum(1 for rec in recs.values() for st in rec["steps"] if st["stage"] == "agent")
    assert n_agent == 7, n_agent  # 개입 1 + 보류 1 + 침묵 0 + 거절 2 + 설정 변경 1(기준만) + 승인 1 + 중복 1(첫 신착만)
    total = {k: v * n_agent for k, v in PER_JUDGMENT.items()}
    assert total == mr.sum_tokens(rec["tokens_total"] for rec in recs.values())
    assert f"| | **전체** | {n_agent} | {total['input']:,} | {total['output']:,} | {total['total']:,} |" in readme, readme
    assert "| 03 | 침묵 (이미 읽은 책) | 0 | 없음 | 없음 | 없음 |" in readme
    print(f"   README: 기록 7건 목록, 토큰 합계 표 (모델 판단 {n_agent}번, 전체 입력 {total['input']:,} / "
          f"출력 {total['output']:,} / 합계 {total['total']:,} = 기록 합계의 합)")

    # 3. 위치 좌표·책표지 URL 없음
    keys = set()
    for s in stems:
        _walk_keys(recs[s], keys)
    assert not keys & mr.STRIP_KEYS, keys & mr.STRIP_KEYS
    base = cp.load_base_profile()
    lat, lon = str(base["home_point"]["lat"]), str(base["home_point"]["lon"])
    for p in out.iterdir():
        text = p.read_text(encoding="utf-8")
        assert lat not in text and lon not in text and "bookImageURL" not in text, p.name
    assert mr.strip_private({"a": {"lat": 1, "lon": 2, "x": [{"bookImageURL": "u", "latitude": 3, "y": 1}]}}) == \
        {"a": {"x": [{"y": 1}]}}
    print("3. 위치 좌표(lat·lon·latitude·longitude)·책표지 URL이 기록 파일에 없음 (기준점은 이름만)")


def check_mismatch(tmp: Path) -> None:
    fixture = _hold_fixture(tmp)
    # 개입이어야 할 기록에 가짜 모델이 '보류'로 답하게 함
    out = tmp / "mismatch"
    with mock.patch.dict(mr.FAKE_ANSWERS, {"01": ("hold", False, "none")}):
        code = mr.main(["--fake", "--out", str(out), "--hold-scenario", str(fixture), "--only", "01", "03"])
    assert code == 1, code
    rec = json.loads((out / "01_intervene.json").read_text(encoding="utf-8"))
    assert rec["match"] is False and rec["steps"][0]["decision"] == "hold", rec["steps"][0]["decision"]
    assert rec["checks"][0] == {"item": "최종 판단", "expected": "개입 (act)",
                                "actual": "보류 (에이전트 hold, 강도 normal)", "ok": False}, rec["checks"][0]
    md = (out / "01_intervene.md").read_text(encoding="utf-8")
    assert "결과: **불일치**" in md and "| 최종 판단 | 개입 (act) | 보류 (에이전트 hold, 강도 normal) | **불일치** |" in md
    readme = (out / "README.md").read_text(encoding="utf-8")
    assert "| 01 | 개입 (찜한 책) | **불일치** | 보류" in readme and "| 03 | 침묵 (이미 읽은 책) | 일치 |" in readme
    assert sorted(p.name for p in out.glob("*.json")) == ["01_intervene.json", "03_silent_already_read.json"]
    print("4. 불일치: 의도(개입)와 다른 판단(보류)을 그대로 기록하고 '불일치' 표시, 종료 코드 1 (--only 01 03)")

    # 보류 시나리오가 없을 때
    out2 = tmp / "no_hold"
    code = mr.main(["--fake", "--out", str(out2), "--hold-scenario", str(tmp / "없는_파일.json"), "--only", "02"])
    rec = json.loads((out2 / "02_hold.json").read_text(encoding="utf-8"))
    assert code == 1 and rec["match"] is False and rec["steps"] == [] and rec["checks"][0]["actual"] == "없음"
    assert "**불일치**" in (out2 / "02_hold.md").read_text(encoding="utf-8")
    print("   보류 시나리오 파일이 없으면 실행하지 않고 '불일치'(시나리오 없음), 종료 코드 1")


def check_fake_not_in_records(tmp: Path) -> None:
    code = mr.main(["--fake", "--out", str(mr.RECORDS_DIR), "--only", "03"])
    assert code == 2, code
    code = mr.main(["--fake", "--out", str(mr.RECORDS_DIR / "sub"), "--only", "03"])
    assert code == 2, code
    assert mr.default_out(True).parent == mr.LOG_DIR and mr.default_out(True).name.startswith("run_records_fake_")
    assert mr.default_out(False) == mr.RECORDS_DIR
    print("5. --fake 결과를 records/에 쓰려 하면 거부(종료 코드 2), 기본 저장 위치는 logs/run_records_fake_<시각>/")


def main() -> None:
    demo_file = ROOT / "data/profiles/demo.json"
    file_hash = hashlib.sha256(demo_file.read_bytes()).hexdigest()
    before = snapshot()
    tmp = Path(tempfile.mkdtemp(prefix="check_run_records_"))
    try:
        with mock.patch.object(mr, "ACTIONS_DIR", tmp / "actions"), \
             mock.patch.object(cp, "_no_http", counting_no_http), \
             mock.patch.object(requests, "get", counting_no_http), \
             mock.patch.object(requests, "post", counting_no_http):
            check_tokens()
            check_records(tmp)
            check_mismatch(tmp)
            check_fake_not_in_records(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    after = snapshot()
    assert after == before, {"before": before, "after": after}
    assert hashlib.sha256(demo_file.read_bytes()).hexdigest() == file_hash
    print("6. 임시 스키마가 모두 지워짐, public의 demo 프로필·판단 기록·처리 기록·승인 요청·대출 상태와 "
          "records/ 폴더·demo.json 파일이 실행 전과 같음")
    assert not http_calls, http_calls
    print("외부 호출 0번 (requests 차단·정보나루는 가짜 함수, LLM은 가짜 모델, LangSmith 추적 끔)")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        if ORIGINAL_SCHEMA_ENV is not None:
            os.environ["NEXTBOOK_DB_SCHEMA"] = ORIGINAL_SCHEMA_ENV
