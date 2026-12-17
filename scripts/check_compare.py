"""Step 4-1 검사: scripts/compare_personalization.py (개인화 비교)가 약속을 지키는지 확인한다.

1. 경우마다 설정이 정확히 1개만 다름
   - (가) 관심 주제: interests.kdc에서 3을 빼고, 화면(settings._apply_prefs)과 똑같이 세부 주제 31·32도 함께 빠짐
   - (나) alert_level만, (다) exclude.keywords만
   - 두 설정을 한꺼번에 바꾸면 비교 실행이 거부함
2. 경우마다 새 임시 스키마(compare_*)에서 재생하고, 끝나면(실패해도) 지워짐. NEXTBOOK_DB_SCHEMA는 원래 값으로 돌아옴
3. 실제 데이터(public)의 demo 프로필·판단 기록·처리 기록·승인 요청이 그대로, data/profiles/demo.json 파일도 그대로
4. --fake 결과: 마크다운·JSON이 --out 폴더에 생기고, 가짜 모델이라 개인화를 확인하지 못했다고 적혀 있음.
   차이는 사전 필터·알림 강도 규칙에서만 생김 ((가)는 차이 없음, (나)는 묶음 4건 → 개입, (다)는 자본주의 신착 → 사전 필터 침묵).
   에이전트가 get_user_profile로 받은 프로필 = 그 경우에 저장한 프로필

LLM은 GenericFakeChatModel, 정보나루는 가짜 함수, requests는 막음, LangSmith 추적 끔 (외부 호출 0번).
실행: uv run python scripts/check_compare.py
"""

import copy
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
import requests  # noqa: E402

from nextbook import db, replay  # noqa: E402

FIRST = "new_arrival:111525:9791193482155"  # 『자본주의는 계속 살아남을 것인가?』
DIGEST_TO_ACT = {FIRST, "new_arrival:111525:9791171174461", "popularity_change:9791164848652:2026-12",
                 "finished_reading:9788962627015"}
BASELINE = {
    FIRST: ("digest", "agent"),
    "new_arrival:111525:9791171174461": ("digest", "agent"),
    "new_arrival:111525:9791169095501": ("silent", "prefilter"),  # 이미 읽은 책
    "wishlist_available:111009:9788936434120": ("act", "agent"),
    "due_soon:111314:9791124137307:D-3": ("act", "agent"),
    "popularity_change:9791164848652:2026-12": ("digest", "agent"),
    "finished_reading:9788962627015": ("digest", "agent"),
}
http_calls: list[str] = []
used_schemas: list[dict] = []


def counting_no_http(url, *args, **kwargs):
    http_calls.append(url)
    raise AssertionError(f"외부 호출 금지: {url}")


def public_snapshot() -> dict:
    """public 스키마의 demo 데이터와 compare_* 스키마 목록. 스키마 환경 변수 없이 읽는다."""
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
    return {"profile": profile, "counts": counts, "compare_schemas": sorted(schemas)}


def recording_process(original):
    """replay.process를 감싸 지금 쓰는 스키마를 기록한다 (임시 스키마 안에서 재생하는지)."""
    def wrapper(events, handler=replay.print_handler):
        schema = os.environ.get("NEXTBOOK_DB_SCHEMA")
        used_schemas.append({"schema": schema, "existed": bool(schema) and cp.schema_exists(schema)})
        return original(events, handler)
    return wrapper


def check_variants() -> None:
    base = cp.load_base_profile()
    assert base == json.loads((ROOT / "data/profiles/demo.json").read_text(encoding="utf-8"))
    expected = {"no_social_science": ["interests.dtl_kdc", "interests.kdc"],
                "alert_active": ["alert_level"], "exclude_capitalism": ["exclude.keywords"]}
    for vid, _, change, paths in cp.VARIANTS:
        variant = cp.make_variant(base, change)
        diff = cp.diff_paths(base, variant)
        assert diff == expected[vid] == sorted(paths), (vid, diff)
        assert len({p.split(".")[0] for p in diff}) == 1, (vid, diff)
        assert base == cp.load_base_profile(), "기준 프로필을 바꾸지 않음 (깊은 복사)"
    a = cp.make_variant(base, cp.remove_interest_topic)
    assert a["interests"]["kdc"] == ["5"] and a["interests"]["dtl_kdc"] == ["00"], a["interests"]
    assert a["interests"]["keywords"] == base["interests"]["keywords"]
    assert cp.make_variant(base, cp.set_alert_active)["alert_level"] == "active"
    assert cp.make_variant(base, cp.add_exclude_keyword)["exclude"]["keywords"] == ["수험서", "자본주의"]

    # (가)가 화면의 저장과 같은지: 선호 설정 화면에서 사회과학만 빼고 저장했을 때 만들어지는 프로필과 비교
    from nextbook.ui import settings
    s = {"s_base": base, "s_kdc": [c for c in base["interests"]["kdc"] if c != "3"],
         "s_keywords": settings.join_list(base["interests"]["keywords"]),
         "s_ex_kdc": list(base["exclude"]["dtl_kdc"]), "s_ex_kw": settings.join_list(base["exclude"]["keywords"])}
    screen = copy.deepcopy(base)
    settings._apply_prefs(s, screen)
    assert screen == a, cp.diff_paths(screen, a)
    print("1. 설정 1개만 다름: (가) interests.kdc·dtl_kdc(화면 저장과 같음, 31·32 함께 빠짐) / (나) alert_level / "
          "(다) exclude.keywords")

    # 두 설정을 한꺼번에 바꾸면 실행이 거부함 (실행 전에 막혀 DB를 쓰지 않음)
    def two_changes(p):
        return cp.set_alert_active(cp.add_exclude_keyword(p))
    with mock.patch.object(cp, "VARIANTS", [("bad", "두 개 바꿈", two_changes, ("alert_level",))]), \
         mock.patch.object(cp, "run_case", side_effect=AssertionError("실행되면 안 됨")):
        try:
            cp.run(True, Path(tempfile.gettempdir()) / "never")
        except AssertionError as e:
            assert "정확히 1개만" in str(e), e
        else:
            raise AssertionError("설정을 두 개 바꿨는데 실행됨")
    print("   설정을 두 개 바꾼 경우는 재생 전에 거부")


def check_run(out_dir: Path) -> None:
    result, md_path, json_path = cp.main(["--fake", "--out", str(out_dir)])
    assert os.environ.get("NEXTBOOK_DB_SCHEMA") is None, "스키마 환경 변수가 원래대로 돌아옴"

    # 임시 스키마: 경우마다 새것, 재생할 때 존재, 지금은 없음
    schemas = [u["schema"] for u in used_schemas]
    assert len(schemas) == 4 and len(set(schemas)) == 4, used_schemas
    assert all(s.startswith(cp.SCHEMA_PREFIX) and s != "public" for s in schemas), schemas
    assert all(u["existed"] for u in used_schemas), used_schemas
    assert not any(cp.schema_exists(s) for s in schemas), "임시 스키마가 남아 있음"
    print(f"2. 임시 스키마 4개({', '.join(schemas)})에서 각각 재생, 끝난 뒤 모두 지워짐")

    # 저장 파일
    assert md_path.parent == out_dir and json_path.parent == out_dir, (md_path, json_path)
    saved = json.loads(json_path.read_text(encoding="utf-8"))
    md = md_path.read_text(encoding="utf-8")
    assert saved["mode"] == "fake" and saved["model_personalization_verified"] is False
    assert saved["note"] == cp.FAKE_NOTE and cp.FAKE_NOTE in md and "**주의**" in md
    assert "개인화)는 이 결과로 확인되지 않습니다" in md
    for phrase in ("개인화가 확인되었", "개인화 확인됨", "개인화를 확인했", "개인화가 확인됨"):
        assert phrase not in md and phrase not in json.dumps(saved, ensure_ascii=False), phrase
    assert "_seen_profiles" not in saved
    assert saved["baseline"]["schema_dropped"] and all(v["schema_dropped"] for v in saved["variants"])
    print(f"3. 결과 저장: {md_path.name}, {json_path.name} (--out 폴더), 가짜 모델 주의 문구 있음·개인화 확인 주장 없음")

    # 판단 결과
    base = saved["baseline"]
    assert len(base["report"]["handled"]) == 7 and not base["report"]["rejected"] and base["profile_matches"]
    got = {eid: (r["decision"], r["stage"]) for eid, r in base["decisions"].items()}
    assert got == BASELINE, got
    variants = {v["id"]: v for v in saved["variants"]}
    for v in variants.values():
        assert len(v["report"]["handled"]) == 7 and v["profile_matches"] and v["agent_saw_saved_profile"], v["id"]
        assert len(v["comparison"]) == 7
    assert variants["no_social_science"]["after"] == {"interests.dtl_kdc": ["00"], "interests.kdc": ["5"]}
    assert not any(r["differs"] for r in variants["no_social_science"]["comparison"]), "가짜 모델은 설정을 보지 않음"
    assert "개인화 여부와 무관함" in md

    b = {r["event_id"]: r for r in variants["alert_active"]["comparison"] if r["differs"]}
    assert set(b) == DIGEST_TO_ACT, set(b)
    for r in b.values():
        assert (r["base"]["decision"], r["changed"]["decision"]) == ("digest", "act")
        assert r["base"]["agent_decision"] == r["changed"]["agent_decision"] == "act"
        assert r["cause"] == "알림 강도 규칙(코드)", r["cause"]

    c = [r for r in variants["exclude_capitalism"]["comparison"] if r["differs"]]
    assert [r["event_id"] for r in c] == [FIRST], c
    assert c[0]["changed"] == {"decision": "silent", "stage": "prefilter", "rule": "excluded",
                               "reason": c[0]["changed"]["reason"]}
    assert "제외 키워드 '자본주의'" in c[0]["changed"]["reason"] and c[0]["cause"] == "사전 필터(코드)"
    assert f"{c[0]['base_label']} → {c[0]['changed_label']}" in md

    # 에이전트가 받은 프로필 = 그 경우에 저장한 프로필 (바뀐 설정이 에이전트까지 전달됨)
    seen = result["_seen_profiles"]
    assert len(seen["baseline"]) == 6 and len(seen["exclude_capitalism"]) == 5, {k: len(v) for k, v in seen.items()}
    assert all(p["alert_level"] == "active" for p in seen["alert_active"])
    assert all(p["interests"]["dtl_kdc"] == ["00"] for p in seen["no_social_science"])
    assert all("자본주의" in p["exclude"]["keywords"] for p in seen["exclude_capitalism"])
    print("4. 가짜 모델 결과: (가) 차이 0건 / (나) 묶음 → 개입 4건(알림 강도 규칙) / (다) 자본주의 신착 → 사전 필터 침묵 1건. "
          "에이전트가 받은 프로필 = 각 경우에 저장한 프로필")


def check_cleanup_on_error() -> None:
    """재생 도중 실패해도 임시 스키마가 지워지고 환경 변수가 돌아오는지."""
    class BrokenAgent:
        def invoke(self, inputs, config=None):
            raise RuntimeError("일부러 낸 오류")

    events = replay.load_scenario(cp.SCENARIO)
    before = len(used_schemas)
    with cp.offline(events):
        try:
            cp.run_case(cp.load_base_profile(), events, agent=BrokenAgent())
        except RuntimeError as e:
            assert "일부러" in str(e)
        else:
            raise AssertionError("오류가 나야 함")
    schema = used_schemas[before]["schema"]
    assert used_schemas[before]["existed"] and not cp.schema_exists(schema), schema
    assert os.environ.get("NEXTBOOK_DB_SCHEMA") is None
    print(f"5. 재생 중 오류가 나도 임시 스키마({schema})가 지워지고 환경 변수가 돌아옴")


def main() -> None:
    demo_file = ROOT / "data/profiles/demo.json"
    file_hash = hashlib.sha256(demo_file.read_bytes()).hexdigest()
    before = public_snapshot()
    out_dir = Path(tempfile.mkdtemp(prefix="check_compare_"))
    try:
        with mock.patch.object(cp, "_no_http", counting_no_http), \
             mock.patch.object(requests, "get", counting_no_http), \
             mock.patch.object(requests, "post", counting_no_http), \
             mock.patch.object(replay, "process", recording_process(replay.process)):
            check_variants()
            check_run(out_dir)
            check_cleanup_on_error()
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)

    after = public_snapshot()
    assert after == before, {"before": before, "after": after}
    assert hashlib.sha256(demo_file.read_bytes()).hexdigest() == file_hash
    state = "있음" if before["profile"] else "없음"
    print(f"6. public의 demo 프로필({state}, updated_at 그대로)·판단 기록 {before['counts']['decisions']['n']}건·"
          f"처리 기록·승인 요청·대출 상태가 실행 전과 같음, demo.json 파일도 그대로")
    assert not http_calls, http_calls
    print("외부 호출 0번 (requests 차단·정보나루는 가짜 함수, LLM은 가짜 모델, LangSmith 추적 끔)")
    print("모두 통과")


if __name__ == "__main__":
    try:
        main()
    finally:
        if ORIGINAL_SCHEMA_ENV is not None:
            os.environ["NEXTBOOK_DB_SCHEMA"] = ORIGINAL_SCHEMA_ENV
