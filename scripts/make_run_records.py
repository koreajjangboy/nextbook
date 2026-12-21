"""Step 4-2 실행 기록: 판단 7종을 임시 DB 스키마에서 실행하고 하나씩 JSON과 마크다운으로 저장한다.

  01 개입        찜한 책 대출 가능 이벤트 → 바로 알림(act)
  02 보류        data/events/demo_hold.json의 이벤트 → 보류(hold)
  03 침묵        이미 읽은 책의 신착 → 사전 필터 침묵(already_read), 모델 호출 없음
  04 승인 거절   알림과 함께 외부 행동이 제안되어 승인 요청(pending)이 생김 → '이 행동만' 거절 →
                 같은 이벤트를 다시 판단해도 같은 행동의 승인 요청이 다시 생기지 않음 (코드로도 한 번 더 확인)
  05 설정 변경   scripts/compare_personalization.py의 (다) 제외 키워드 추가를 재사용:
                 기준 설정에서 알린 신착이, 설정 1개를 바꾼 뒤 다시 판단하면 사전 필터 침묵(excluded)
  06 승인과 실행 04와 같은 이벤트에서 외부 행동 제안 → 승인 → 승인한 미리보기 내용 그대로 결과물 파일로 실행
  07 중복·해결   관심 주제 신착 알림 → 같은 이벤트 재입력은 건너뜀 → 다음 날 같은 책 신착은 사전 필터(repeat_limit) →
                 반납한 책의 기한 D-1은 사전 필터(already_returned). 3·4의 이벤트는 demo_basic.json을 복사해 만든 가상 이벤트

이벤트는 data/events/demo_basic.json(01, 03~07)과 demo_hold.json(02)에서 가져오고,
프로필은 data/profiles/demo.json을 쓴다. 기록마다 새 임시 스키마(compare_xxxxxxxx)에서 실행하고 끝나면(실패해도) 지운다.
실제 데이터(public 스키마)의 demo 프로필·판단 기록은 읽지도 쓰지도 않는다
(실제 모델 실행일 때만 public의 도서관 목록을 임시 스키마로 복사한다. 빈 목록 때문에 자동 갱신 호출이 돌지 않게).

기록 내용: 입력 이벤트, 설정 요약, 판단, 이유, 확인한 사실, 호출한 도구, 최종 행동, 모델, 토큰, LangSmith 실행 id, 실행 시각.
위치 좌표(lat·lon·latitude·longitude)와 책표지 URL(bookImageURL)은 기록에서 뺀다.
의도한 판단과 실제 판단이 다르면 값을 고치지 않고 '불일치'로 표시하고, 끝에 종료 코드 1을 돌려준다.

저장 위치:
  실제 모델   records/ (커밋용. logs/는 커밋되지 않음) + records/README.md(기록 목록·토큰 합계 표, 자동 생성)
  --fake      logs/run_records_fake_<시각>/ (records/에는 쓰지 않음)

실행:
  uv run python scripts/make_run_records.py                 # 실제 모델(LLM_MODEL). OpenAI·정보나루 호출, LangSmith는 .env 설정대로
  uv run python scripts/make_run_records.py --only 02 04    # 일부만 다시 (README는 records/의 기록 전체로 다시 만듦)
  uv run python scripts/make_run_records.py --fake          # GenericFakeChatModel, 외부 호출 0번
"""

import argparse
import copy
import json
import os
import sys
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

import compare_personalization as cp  # noqa: E402  (임시 스키마, 설정 바꾸기, 가짜 정보나루를 재사용)

BASIC_SCENARIO = ROOT / "data" / "events" / "demo_basic.json"
HOLD_SCENARIO = ROOT / "data" / "events" / "demo_hold.json"
RECORDS_DIR = ROOT / "records"
LOG_DIR = ROOT / "logs"
ACTIONS_DIR = LOG_DIR / "run_records_actions"  # 06에서 승인해 실행한 결과물 (내용은 기록에도 그대로 남김)
USER = cp.USER
RECORD_FORMAT = "nextbook-run-record/1"

WISHLIST_EVENT = "wishlist_available:111009:9788936434120"  # 찜한 책 대출 가능
READ_EVENT = "new_arrival:111525:9791169095501"             # 이미 읽은 책의 신착
SETTINGS_EVENT = "new_arrival:111525:9791193482155"         # 관심 주제(사회과학, 경제) 신착
DUE_EVENT = "due_soon:111314:9791124137307:D-3"            # 반납 기한 D-3 (07에서 반납 뒤 D-1로 복사)
SETTINGS_VARIANT = "exclude_capitalism"                     # compare_personalization.VARIANTS의 (다)

KINDS = [  # (번호, 파일 이름, 제목)
    ("01", "01_intervene", "개입 (추천)"),
    ("02", "02_hold", "보류"),
    ("03", "03_silent_already_read", "침묵 (이미 읽은 책)"),
    ("04", "04_approval_rejected", "승인 거절과 같은 행동 재제안 차단"),
    ("05", "05_settings_rejudge", "설정 변경 후 재판단"),
    ("06", "06_approval_executed", "승인과 실행"),
    ("07", "07_duplicate_resolved", "중복·해결 건 침묵"),
]

LABELS = {"act": "개입", "digest": "묶음", "hold": "보류", "silent": "침묵", None: "기록 없음"}
NOTIFIED = ("act", "digest")
STRIP_KEYS = {"lat", "lon", "latitude", "longitude", "bookImageURL"}  # 위치 좌표, 책표지 URL

FAKE_MODEL = "GenericFakeChatModel (가짜 모델, 기록마다 정해진 답)"
FAKE_NOTE = ("가짜 모델(GenericFakeChatModel) 실행 결과입니다. 판단은 기록마다 정해 둔 답이고 근거를 확인하지 않았습니다. "
             "흐름과 기록 형식을 점검하는 용도이며 제출용 실행 기록이 아닙니다.")
REAL_NOTE = ("실제 모델 실행 결과입니다. 모델의 판단은 실행마다 달라질 수 있습니다. "
             "의도와 다른 판단은 고치지 않고 '불일치'로 표시했습니다.")


# ---------------------------------------------------------------- 공통: 정리, 설정 요약


def strip_private(value):
    """위치 좌표와 책표지 URL을 지운 깊은 복사본."""
    if isinstance(value, dict):
        return {k: strip_private(v) for k, v in value.items() if k not in STRIP_KEYS}
    if isinstance(value, list):
        return [strip_private(v) for v in value]
    return value


def settings_summary(profile: dict) -> dict:
    """기록에 남길 설정 요약 (기준점은 이름만, 좌표는 뺌)."""
    def books(name, keys):
        return [{k: b.get(k) for k in keys if b.get(k) is not None} for b in profile.get(name, [])]

    return strip_private({
        "user_id": profile.get("user_id"),
        "libraries": [{k: lib.get(k) for k in ("lib_code", "lib_name", "priority")}
                      for lib in profile.get("libraries", [])],
        "home_point": (profile.get("home_point") or {}).get("label"),
        "nearby_radius_km": profile.get("nearby_radius_km"),
        "interests": profile.get("interests"),
        "exclude": profile.get("exclude"),
        "alert_level": profile.get("alert_level"),
        "approval_required": profile.get("approval_required"),
        "read_books": books("read_books", ("isbn13", "title", "finished_on")),
        "wishlist": books("wishlist", ("isbn13", "title", "added_on")),
        "loans": books("loans", ("isbn13", "title", "lib_code", "due_date")),
    })


def sum_tokens(items) -> dict | None:
    """토큰 {input, output, total}을 더한다. None은 건너뛰고, 모두 None이면 None."""
    total, found = {"input": 0, "output": 0, "total": 0}, False
    for t in items:
        if t:
            found = True
            for k in total:
                total[k] += int(t.get(k) or 0)
    return total if found else None


def _iso(value) -> str | None:
    if value is None:
        return None
    return value.isoformat(timespec="seconds") if hasattr(value, "isoformat") else str(value)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def check(item: str, expected: str, actual: str, ok: bool) -> dict:
    return {"item": item, "expected": expected, "actual": actual, "ok": bool(ok)}


# ---------------------------------------------------------------- 가짜 모델 (--fake)

# 기록마다 정해 둔 답: (decision, urgent, proposed_action). 설정·근거는 보지 않는다.
FAKE_ANSWERS = {
    "01": ("act", True, "none"),
    "02": ("hold", False, "none"),
    "03": ("act", False, "none"),  # 사전 필터에서 걸려야 하므로 불리면 안 됨
    "04": ("act", True, "reservation_guide"),
    "05": ("act", False, "none"),
    "06": ("act", True, "kakao_message"),
    "07": ("act", False, "none"),  # 급하지 않은 act → 알림 강도 규칙으로 묶음 (05 기준과 같음)
}
# 가짜 답변 두 개(도구 호출, Judgment)에 붙이는 토큰. 판단 1번 = 입력 360, 출력 55, 합계 415
FAKE_USAGE = ((120, 15), (240, 40))


def _event_body(inputs: dict) -> dict:
    content = inputs["messages"][-1]["content"]
    return json.loads(content.split("```json", 1)[1].rsplit("```", 1)[0])


class FakeAgent:
    """진짜 판단 에이전트(create_deep_agent)에 GenericFakeChatModel을 넣어 돌린다.
    get_user_profile·get_history를 부른 뒤 정해진 Judgment를 낸다. 답변마다 usage_metadata를 붙인다."""

    def __init__(self, answer: tuple[str, bool, str]):
        self.answer = answer
        self.calls = 0
        self._seq = 0

    def _id(self) -> str:
        self._seq += 1
        return f"rec{self._seq}"

    def invoke(self, inputs, config=None):
        from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
        from langchain_core.messages import AIMessage

        from nextbook import judge

        class FakeToolModel(GenericFakeChatModel):
            def bind_tools(self, tools, **kw):
                return self

        self.calls += 1
        body = _event_body(inputs)
        isbn = (body["payload"].get("book") or {}).get("isbn13", "")
        decision, urgent, action = self.answer

        def usage(i):
            inp, out = FAKE_USAGE[i]
            return {"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out}

        model = FakeToolModel(messages=iter([
            AIMessage(content="", usage_metadata=usage(0), tool_calls=[
                {"name": "get_user_profile", "args": {"user_id": USER}, "id": self._id()},
                {"name": "get_history", "args": {"isbn13": isbn, "user_id": USER}, "id": self._id()}]),
            AIMessage(content="", usage_metadata=usage(1), tool_calls=[{"name": "Judgment", "id": self._id(), "args": {
                "decision": decision, "urgent": urgent, "proposed_action": action,
                "reason": f"[가짜 모델 고정 답] {body['type']} 이벤트는 {decision}",
                "evidence": ["가짜 모델: 근거를 확인하지 않음"]}}]),
        ]))
        return judge.build_judge_agent(model=model).invoke(inputs, config=config)


# ---------------------------------------------------------------- 실행: 임시 스키마, 처리 흐름, 기록 읽기


class Pipeline:
    """처리 흐름(사전 필터 → 에이전트 판단)과, 판단마다 나온 Outcome(외부 행동 제안 결과 포함)을 모은다."""

    def __init__(self, agent=None):
        from nextbook import judge, prefilter

        self.outcomes: dict[int, object] = {}
        judge_handler = judge.make_handler(agent)  # agent가 None이면 처음 판단할 때 실제 모델로 만든다

        def collect(event):
            outcome = judge_handler(event)
            self.outcomes[outcome.decision_id] = outcome
            return outcome

        self.handler = prefilter.make_handler(collect)

    def process(self, events: list[dict]):
        from nextbook import replay
        return replay.process(events, self.handler)


def _prepare_schema(profile: dict, real: bool) -> None:
    from nextbook import library_store, profile_store
    if real:
        try:
            library_store.copy_from("public")
        except Exception as e:  # public에 도서관 목록이 없으면 처음 쓸 때 자동 갱신으로 채워짐
            print(f"  (도서관 목록 복사 실패, 자동 갱신에 맡김: {type(e).__name__}: {e})")
    profile_store.save_profile(profile)


def _rows(event_id: str | None = None) -> list[dict]:
    from nextbook import history_store
    rows = sorted(history_store.recent_decisions(USER, limit=1000), key=lambda r: r["id"])
    return [r for r in rows if event_id is None or r["event_id"] == event_id]


def _approvals(decision_id: int) -> list[dict]:
    from nextbook import db
    with db.connect() as conn:
        return conn.execute(
            "SELECT id, action, status, note, payload->>'reject_scope' AS reject_scope, requested_at, decided_at "
            "FROM approvals WHERE decision_id = %s ORDER BY id", (decision_id,)).fetchall()


def _pending_count(isbn13: str, action: str) -> int:
    from nextbook import db
    with db.connect() as conn:
        return conn.execute(
            "SELECT count(*) AS n FROM approvals WHERE user_id = %s AND isbn13 = %s AND action = %s "
            "AND status = 'pending'", (USER, isbn13, action)).fetchone()["n"]


NOTIFY_TEXT = {"act": "바로 알림", "digest": "이번 주 묶음에 넣음", "hold": "알리지 않고 알림함에만 둠",
               "silent": "알리지 않음"}


def make_step(label: str, row: dict, raw_event: dict, pipeline: Pipeline, fake: bool) -> dict:
    """판단 기록 한 줄 → 기록의 한 단계."""
    d = row["detail"] or {}
    agent = d.get("stage") == "agent"
    outcome = pipeline.outcomes.get(row["id"])
    proposal = None
    if agent and d.get("proposed_action", "none") != "none":
        result = getattr(outcome, "action", None) or {}
        proposal = {"action": d["proposed_action"],
                    "result": result.get("status") or "not_created",
                    **({"result_reason": result["reason"]} if result.get("reason") else {})}
        if not result:
            proposal["result_reason"] = "알리지 않는 결정이라 승인 요청을 만들지 않음"
    final_action = {
        "notification": NOTIFY_TEXT.get(row["decision"], row["decision"]),
        "proposed_action": d.get("proposed_action", "none") if agent else "none",
        "proposal": proposal,
        "approvals": [{"id": a["id"], "action": a["action"], "status": a["status"],
                       "reject_scope": a["reject_scope"], "note": a["note"]} for a in _approvals(row["id"])],
    }
    if not agent:
        final_action["notification"] = f"사전 필터에서 침묵 (규칙 {d.get('rule')}), 알림·행동 없음"
    card = d.get("card")
    return strip_private({
        "label": label,
        "event": raw_event,
        "decision_id": row["id"],
        "decision": row["decision"],
        "decision_label": LABELS.get(row["decision"], row["decision"]),
        "stage": d.get("stage"),
        "rule": d.get("rule"),
        "agent_decision": d.get("agent_decision"),
        "urgent": d.get("urgent"),
        "alert_level": d.get("alert_level"),
        "reason": row["reason"],
        "evidence": d.get("evidence", []) if agent else [f"사전 필터 규칙 '{d.get('rule')}' (코드로 판단)"],
        "tools_called": d.get("tools_called", []) if agent else [],
        "final_action": final_action,
        "card": {k: card.get(k) for k in ("status", "status_text", "best", "where", "due_date", "days_left")
                 if k in card} if card else None,
        "card_error": d.get("card_error"),
        "model": (FAKE_MODEL if fake else d.get("model")) if agent else None,
        "tokens": d.get("tokens") if agent else None,
        "langsmith_run_id": d.get("langsmith_run_id") if agent else None,
        "decided_at": _iso(row["created_at"]),
    })


def _missing_step(label: str, raw_event: dict) -> dict:
    return {"label": label, "event": strip_private(raw_event), "decision": None, "decision_label": LABELS[None],
            "stage": None, "reason": None, "evidence": [], "tools_called": [], "final_action": None,
            "model": None, "tokens": None, "langsmith_run_id": None, "decided_at": None}


def _decision_text(step: dict) -> str:
    text = step.get("decision_label") or LABELS[None]
    if step.get("stage") == "prefilter":
        return f"{text} (사전 필터 {step.get('rule')})"
    if step.get("stage") == "agent":
        return f"{text} (에이전트 {step.get('agent_decision')}, 강도 {step.get('alert_level')})"
    return text


# ---------------------------------------------------------------- 기록 7종


def _agent(kind: str, fake: bool):
    return FakeAgent(FAKE_ANSWERS[kind]) if fake else None


def run_intervene(ctx: dict) -> dict:
    raw = ctx["basic"][WISHLIST_EVENT]
    with cp.temp_schema():
        _prepare_schema(ctx["profile"], ctx["real"])
        p = Pipeline(_agent("01", ctx["fake"]))
        p.process([raw])
        rows = _rows(raw["event_id"])
        step = make_step("찜한 책 대출 가능", rows[-1], raw, p, ctx["fake"]) if rows else _missing_step("찜한 책 대출 가능", raw)
    return {"intended": "개입(act): 찜한 책이 주 이용 도서관에서 대출 가능해져 바로 알림",
            "events": [raw], "steps": [step],
            "checks": [check("최종 판단", "개입 (act)", _decision_text(step), step["decision"] == "act")]}


def run_hold(ctx: dict) -> dict:
    path = ctx["hold_scenario"]
    if not path.exists():
        return {"intended": "보류(hold): 관련은 있지만 지금은 알리지 않음", "events": [], "steps": [],
                "checks": [check("시나리오 파일", f"{_rel(path)} 있음", "없음", False)],
                "notes": [f"{_rel(path)}이 없어 실행하지 않음. 보류 시나리오를 만들 데이터가 예시 캐시에 없음 (plan.md Step 4-2 참고)"]}
    from nextbook import replay
    events = replay.load_scenario(path)
    with cp.temp_schema():
        _prepare_schema(ctx["profile"], ctx["real"])
        p = Pipeline(_agent("02", ctx["fake"]))
        p.process(events)
        steps, checks = [], []
        for raw in sorted(events, key=lambda e: e["occurred_at"]):
            rows = _rows(raw["event_id"])
            title = (raw["payload"].get("book") or {}).get("bookname") or raw["event_id"]
            step = make_step(title, rows[-1], raw, p, ctx["fake"]) if rows else _missing_step(title, raw)
            steps.append(step)
            checks.append(check(f"최종 판단: {raw['event_id']}", "보류 (hold)", _decision_text(step),
                                step["decision"] == "hold"))
    return {"intended": "보류(hold): 관심 키워드가 소재로만 나오고 주제분류는 선호 주제가 아니라 근거가 약함", "events": events,
            "scenario": _rel(path), "steps": steps, "checks": checks}


def run_silent_read(ctx: dict) -> dict:
    raw = ctx["basic"][READ_EVENT]
    agent = _agent("03", ctx["fake"])
    with cp.temp_schema():
        _prepare_schema(ctx["profile"], ctx["real"])
        p = Pipeline(agent)
        p.process([raw])
        rows = _rows(raw["event_id"])
        step = make_step("이미 읽은 책의 신착", rows[-1], raw, p, ctx["fake"]) if rows else _missing_step("이미 읽은 책의 신착", raw)
    return {"intended": "침묵(silent): 이미 읽은 책이라 사전 필터(already_read)에서 모델 없이 침묵",
            "events": [raw], "steps": [step],
            "checks": [
                check("최종 판단", "침묵 (사전 필터 already_read)", _decision_text(step),
                      step["decision"] == "silent" and step["stage"] == "prefilter"
                      and step.get("rule") == "already_read"),
                check("모델 호출", "없음", "없음" if not p.outcomes else f"{len(p.outcomes)}번", not p.outcomes),
            ]}


def run_rejected(ctx: dict) -> dict:
    from nextbook import actions, profile_store
    from nextbook.events import validate

    raw = ctx["basic"][WISHLIST_EVENT]
    isbn = raw["payload"]["book"]["isbn13"]
    checks, steps, notes = [], [], []
    with cp.temp_schema():
        _prepare_schema(ctx["profile"], ctx["real"])
        p = Pipeline(_agent("04", ctx["fake"]))
        p.process([raw])
        rows = _rows(raw["event_id"])
        if not rows:
            steps.append(_missing_step("1차 판단", raw))
            checks.append(check("1차 판단", "알림 + 외부 행동 제안", "기록 없음", False))
            return {"intended": "", "events": [raw], "steps": steps, "checks": checks}
        first = rows[-1]
        outcome = p.outcomes.get(first["id"])
        action = (first["detail"] or {}).get("proposed_action", "none")
        approval = getattr(outcome, "action", None) or {}
        checks.append(check("1차 판단", "알림 (개입 또는 묶음)", LABELS.get(first["decision"]),
                            first["decision"] in NOTIFIED))
        made = approval.get("status") == "pending"
        checks.append(check("외부 행동 제안 → 승인 요청", "승인 대기(pending) 요청 생김",
                            f"{action}: {approval.get('status') or '요청 없음'}", made))

        if made:
            # 사용자가 '이 행동만' 거절 (책 알림은 계속)
            decided = actions.reject(approval["approval_id"], note="실행 기록: 이 행동만 거절", scope="action")
            checks.append(check("거절 기록", "rejected, 범위 action",
                                f"{decided['status']}, 범위 {decided['payload'].get('reject_scope')}",
                                decided["status"] == "rejected" and decided["payload"].get("reject_scope") == "action"))
        steps.append(make_step("1차 판단 → 승인 요청 → 거절", first, raw, p, ctx["fake"]))

        if made:
            # 같은 이벤트를 다시 판단 (거절한 행동을 다시 제안하는지)
            p.handler(validate(raw))
            second = _rows(raw["event_id"])[-1]
            step2 = make_step("거절 뒤 같은 이벤트 재판단", second, raw, p, ctx["fake"])
            steps.append(step2)
            again = (second["detail"] or {}).get("proposed_action")
            o2 = p.outcomes.get(second["id"])
            how = ("모델이 같은 행동을 다시 제안했고 코드가 막음" if again == action
                   and getattr(o2, "action", None) and o2.action.get("status") == "skipped"
                   else "모델이 같은 행동을 다시 제안하지 않음" if again != action
                   else f"모델이 다시 제안함: {getattr(o2, 'action', None)}")
            pending = _pending_count(isbn, action)
            checks.append(check("재판단 뒤 같은 행동의 새 승인 요청", "없음 (대기 0건)", f"대기 {pending}건 ({how})",
                                pending == 0))
            # 코드로 한 번 더: 같은 책·같은 행동을 직접 제안해도 요청이 만들어지지 않아야 함
            card = (second["detail"] or {}).get("card") or (first["detail"] or {}).get("card")
            direct = actions.propose(validate(raw), action, card, profile_store.load_profile(USER),
                                     second["id"], "실행 기록: 거절한 행동 재제안 확인")
            checks.append(check("코드 확인: 거절한 행동을 다시 제안", "skipped (요청 안 만듦)",
                                f"{direct['status']}" + (f" ({direct.get('reason')})" if direct.get("reason") else ""),
                                direct["status"] == "skipped"))
            if direct["status"] != "skipped":
                notes.append("코드 확인에서 승인 요청이 다시 만들어짐 (임시 스키마라 실제 데이터에는 남지 않음)")
            step2["final_action"]["code_check"] = direct
    return {"intended": "알림과 함께 외부 행동을 제안 → 승인 요청 → '이 행동만' 거절 → 같은 행동은 다시 요청되지 않음",
            "events": [raw], "steps": steps, "checks": checks, "notes": notes}


def run_settings(ctx: dict) -> dict:
    raw = ctx["basic"][SETTINGS_EVENT]
    vid, title, change, expected = next(v for v in cp.VARIANTS if v[0] == SETTINGS_VARIANT)
    base = ctx["profile"]
    changed = cp.make_variant(base, change)
    paths = cp.diff_paths(base, changed)
    if sorted(paths) != sorted(expected) or len({x.split(".")[0] for x in paths}) != 1:
        raise AssertionError(f"설정이 정확히 1개만 바뀌지 않음 {paths}")

    steps, summaries = [], []
    for label, profile, kind in (("기준 설정", base, "05"), (f"바꾼 설정: {title}", changed, "05")):
        with cp.temp_schema():
            _prepare_schema(profile, ctx["real"])
            p = Pipeline(_agent(kind, ctx["fake"]))
            p.process([raw])
            rows = _rows(raw["event_id"])
            steps.append(make_step(label, rows[-1], raw, p, ctx["fake"]) if rows else _missing_step(label, raw))
            summaries.append(cp._row_summary(rows[-1] if rows else None))
    b, n = steps
    return {"intended": "기준 설정에서 알린 신착이, 제외 키워드를 더한 뒤 다시 판단하면 사전 필터(excluded)에서 침묵",
            "events": [raw], "steps": steps,
            "settings_change": {"variant": vid, "title": title, "paths": paths,
                                "before": {x: cp.get_path(base, x) for x in paths},
                                "after": {x: cp.get_path(changed, x) for x in paths},
                                "cause": cp.change_cause(*summaries)},
            "changed_settings": settings_summary(changed),
            "checks": [
                check("기준 설정 판단", "알림 (개입 또는 묶음)", _decision_text(b), b["decision"] in NOTIFIED),
                check("바꾼 설정 판단", "침묵 (사전 필터 excluded)", _decision_text(n),
                      n["decision"] == "silent" and n["stage"] == "prefilter" and n.get("rule") == "excluded"),
            ]}


def run_approved(ctx: dict) -> dict:
    """06: 04와 같은 이벤트에서 외부 행동 제안 → 승인 → 실행(결과물 파일). 실행한 내용을 기록에 그대로 남긴다."""
    from nextbook import actions, history_store

    raw = ctx["basic"][WISHLIST_EVENT]
    checks, steps = [], []
    with cp.temp_schema():
        _prepare_schema(ctx["profile"], ctx["real"])
        p = Pipeline(_agent("06", ctx["fake"]))
        p.process([raw])
        rows = _rows(raw["event_id"])
        if not rows:
            steps.append(_missing_step("판단 → 승인 요청 → 승인", raw))
            checks.append(check("판단", "알림 + 외부 행동 제안", "기록 없음", False))
            return {"intended": "", "events": [raw], "steps": steps, "checks": checks}
        row = rows[-1]
        action = (row["detail"] or {}).get("proposed_action", "none")
        approval = getattr(p.outcomes.get(row["id"]), "action", None) or {}
        checks.append(check("판단", "알림 (개입 또는 묶음)", LABELS.get(row["decision"]), row["decision"] in NOTIFIED))
        made = approval.get("status") == "pending"
        checks.append(check("외부 행동 제안 → 승인 요청", "승인 대기(pending) 요청 생김",
                            f"{action}: {approval.get('status') or '요청 없음'}", made))
        executed = None
        if made:
            # 사용자가 승인 → 미리보기 내용 그대로 결과물 파일로 실행 (바깥으로 보내지 않음)
            # 결과물은 앱의 logs/actions/가 아니라 기록용 폴더에 (임시 스키마의 승인 번호가 앱의 번호와 겹치지 않게)
            with mock.patch.object(actions, "OUTPUT_DIR", ACTIONS_DIR):
                result = actions.approve(approval["approval_id"], note="실행 기록: 승인")
            saved = history_store.get_approval(approval["approval_id"])
            out = Path(result.get("output") or "")
            out = out if out.is_absolute() else ROOT / out
            content = out.read_text(encoding="utf-8").strip() if out.exists() else ""
            executed = {"approval_id": approval["approval_id"], "action": action,
                        "label": saved["payload"].get("label"), "executed_at": result.get("executed_at"),
                        "output": str(result.get("output") or "").replace("\\", "/"), "content": content}
            checks.append(check("승인 기록", "approved", saved["status"], saved["status"] == "approved"))
            checks.append(check("실행 결과", "결과물 파일에 승인한 미리보기 내용이 저장됨",
                                f"{executed['output']} ({len(content)}자)" if content else "결과물 없음",
                                bool(content) and content == saved["payload"]["preview"]["content"].strip()))
        step = make_step("판단 → 승인 요청 → 승인 → 실행", row, raw, p, ctx["fake"])
        if executed:
            step["final_action"]["executed"] = executed
        steps.append(step)
    return {"intended": "알림과 함께 외부 행동을 제안 → 승인 요청 → 사용자가 승인 → 승인한 내용 그대로 실행",
            "events": [raw], "steps": steps, "checks": checks}


def _derived(raw: dict, event_id: str, occurred_at: str, **payload) -> dict:
    """원래 이벤트를 복사해 id·시각·payload 일부만 바꾼 이벤트 (중복·해결 건 기록용)."""
    ev = copy.deepcopy(raw)
    ev["event_id"], ev["occurred_at"] = event_id, occurred_at
    ev["payload"].update(payload)
    return ev


def run_duplicate(ctx: dict) -> dict:
    """07: 중복·해결 건에는 개입하지 않음.
    (1) 관심 주제 신착을 판단(알림) → (2) 같은 이벤트가 다시 들어옴: 재생기가 처리한 이벤트로 건너뜀 →
    (3) 다음 날 다른 도서관에 같은 책 신착: 이미 알린 책이라 사전 필터(repeat_limit) 침묵 →
    (4) 반납 D-3 알림 뒤 사용자가 반납 → D-1 이벤트: 이미 해결된 건이라 사전 필터(already_returned) 침묵."""
    from nextbook import profile_store

    arrival = ctx["basic"][SETTINGS_EVENT]
    due = ctx["basic"][DUE_EVENT]
    isbn_due = due["payload"]["book"]["isbn13"]
    again = _derived(arrival, f"new_arrival:111009:{arrival['payload']['book']['isbn13']}:2026-12-17",
                     "2026-12-17T08:00:00+09:00", lib_code="111009", lib_name="서울특별시교육청구로도서관")
    due_d1 = _derived(due, due["event_id"].replace(":D-3", ":D-1"), "2026-12-18T08:00:00+09:00",
                      days_left=1, stage="D-1") if ":D-3" in due["event_id"] else None
    steps, checks, events = [], [], [arrival, again] + ([due_d1] if due_d1 else [])
    with cp.temp_schema():
        _prepare_schema(ctx["profile"], ctx["real"])
        p = Pipeline(_agent("07", ctx["fake"]))

        p.process([arrival])
        rows = _rows(arrival["event_id"])
        first = make_step("관심 주제 신착", rows[-1], arrival, p, ctx["fake"]) if rows else _missing_step("관심 주제 신착", arrival)
        steps.append(first)
        checks.append(check("1. 관심 주제 신착", "알림 (개입 또는 묶음)", _decision_text(first), first["decision"] in NOTIFIED))

        n_before = len(_rows())
        report = p.process([arrival])
        skipped = arrival["event_id"] in report.skipped and len(_rows()) == n_before
        checks.append(check("2. 같은 이벤트가 다시 들어옴", "처리한 이벤트로 건너뜀 (판단 기록·모델 호출 없음)",
                            f"건너뜀 {len(report.skipped)}건, 새 판단 {len(_rows()) - n_before}건", skipped))

        p.process([again])
        rows = _rows(again["event_id"])
        st = make_step("다음 날 다른 도서관에 같은 책 신착", rows[-1], again, p, ctx["fake"]) if rows \
            else _missing_step("다음 날 다른 도서관에 같은 책 신착", again)
        steps.append(st)
        checks.append(check("3. 이미 알린 책의 신착", "침묵 (사전 필터 repeat_limit)", _decision_text(st),
                            st["decision"] == "silent" and st["stage"] == "prefilter" and st.get("rule") == "repeat_limit"))

        if due_d1:
            # 사용자가 책을 반납함 (대출 목록에서 빠짐) → 이미 해결된 건
            prof = profile_store.load_profile(USER)
            prof["loans"] = [b for b in prof.get("loans", []) if b.get("isbn13") != isbn_due]
            profile_store.save_profile(prof)
            p.process([due_d1])
            rows = _rows(due_d1["event_id"])
            st = make_step("반납한 뒤 들어온 반납 기한 D-1", rows[-1], due_d1, p, ctx["fake"]) if rows \
                else _missing_step("반납한 뒤 들어온 반납 기한 D-1", due_d1)
            steps.append(st)
            checks.append(check("4. 이미 반납한 책의 기한 알림", "침묵 (사전 필터 already_returned)", _decision_text(st),
                                st["decision"] == "silent" and st["stage"] == "prefilter"
                                and st.get("rule") == "already_returned"))
    notes = ["2는 재생기가 처리한 이벤트 id를 기억해 건너뛴 것이라 판단 기록이 없어 단계로 남기지 않음",
             "3·4의 이벤트는 demo_basic.json의 이벤트를 복사해 id·시각·도서관(3)·남은 날(4)만 바꾼 가상 이벤트, "
             "4의 반납은 임시 스키마의 프로필 대출 목록에서 그 책을 뺀 것"]
    return {"intended": "중복·해결 건에는 개입하지 않음: 같은 이벤트는 건너뛰고, 이미 알린 책·이미 반납한 책은 모델 없이 침묵",
            "events": events, "steps": steps, "checks": checks, "notes": notes}


RUNNERS = {"01": run_intervene, "02": run_hold, "03": run_silent_read, "04": run_rejected, "05": run_settings,
           "06": run_approved, "07": run_duplicate}


# ---------------------------------------------------------------- 저장: JSON, 마크다운, README


def _rel(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(path)


def _cell(text) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def _tok(t: dict | None, key: str) -> str:
    return "없음" if not t else f"{t[key]:,}"


def to_markdown(rec: dict) -> str:
    fake = rec["mode"] == "fake"
    state = "일치" if rec["match"] else "**불일치**"
    t = rec["tokens_total"]
    lines = [f"# 실행 기록 {rec['number']}: {rec['title']}" + (" (가짜 모델)" if fake else ""), "",
             f"- 결과: {state}",
             f"- 실행 시각: {rec['executed_at']}",
             f"- 모델: {', '.join(rec['models']) or '호출 없음'}",
             f"- 토큰 합계: " + ("없음" if not t else f"입력 {t['input']:,} / 출력 {t['output']:,} / 합계 {t['total']:,}"),
             f"- 의도: {rec['intended']}", "",
             f"> {'**주의** ' if fake else ''}{rec['note']}", "",
             "## 의도한 판단과 실제 판단", "", "| 항목 | 의도 | 실제 | 결과 |", "|---|---|---|---|"]
    for c in rec["checks"]:
        lines.append(f"| {_cell(c['item'])} | {_cell(c['expected'])} | {_cell(c['actual'])} | "
                     f"{'일치' if c['ok'] else '**불일치**'} |")
    for n in rec.get("notes") or []:
        lines += ["", f"- {n}"]
    s = rec["settings"]
    lines += ["", "## 설정 요약", "",
              f"- 주 이용 도서관: " + ", ".join(f"{x['lib_name']}({x['lib_code']})" for x in s["libraries"]),
              f"- 기준점: {s['home_point']}, 근처 반경 {s['nearby_radius_km']}km",
              f"- 관심 주제: KDC {s['interests'].get('kdc')}, 키워드 {s['interests'].get('keywords')}",
              f"- 제외 조건: 부가기호 {s['exclude'].get('add_code')}, 주제 {s['exclude'].get('dtl_kdc')}, "
              f"키워드 {s['exclude'].get('keywords')}",
              f"- 알림 강도: {s['alert_level']}, 승인이 필요한 행동: {s['approval_required']}",
              f"- 읽은 책 {len(s['read_books'])}권, 찜한 책 {len(s['wishlist'])}권, 대출 중 {len(s['loans'])}권"]
    sc = rec.get("settings_change")
    if sc:
        lines += [f"- 바꾼 설정 (1개): " + ", ".join(
            f"`{p}` {json.dumps(sc['before'][p], ensure_ascii=False)} → {json.dumps(sc['after'][p], ensure_ascii=False)}"
            for p in sc["paths"]) + f" — 판단이 달라진 곳: {sc['cause']}"]
    for i, st in enumerate(rec["steps"], 1):
        fa = st.get("final_action") or {}
        lines += ["", f"## 단계 {i}. {st['label']}", "",
                  f"- 판단: {_decision_text(st)}",
                  f"- 이유: {st.get('reason') or '-'}",
                  "- 확인한 사실:" + ("" if st.get("evidence") else " -")]
        lines += [f"  - {e}" for e in st.get("evidence") or []]
        lines += [f"- 호출한 도구: {', '.join(st.get('tools_called') or []) or '없음'}",
                  f"- 최종 행동: {fa.get('notification', '-')}"]
        if fa.get("proposal"):
            pr = fa["proposal"]
            lines.append(f"  - 외부 행동 제안: {pr['action']} → {pr['result']}"
                         + (f" ({pr['result_reason']})" if pr.get("result_reason") else ""))
        for a in fa.get("approvals") or []:
            lines.append(f"  - 승인 요청 #{a['id']} {a['action']}: {a['status']}"
                         + (f", 거절 범위 {a['reject_scope']}" if a.get("reject_scope") else ""))
        if fa.get("code_check"):
            lines.append(f"  - 코드 확인(같은 행동 직접 제안): {fa['code_check'].get('status')}")
        if fa.get("executed"):
            ex = fa["executed"]
            lines += [f"  - 실행: 승인 요청 #{ex['approval_id']} {ex.get('label') or ex['action']}, "
                      f"{ex.get('executed_at')}, 결과물 `{ex.get('output')}`", "", "실행한 내용 (결과물 그대로):", "",
                      "````text", ex.get("content") or "", "````", ""]
        if st.get("card"):
            lines.append(f"- 카드 상태: {st['card'].get('status_text')}")
        t = st.get("tokens")
        lines += [f"- 모델: {st.get('model') or '호출 없음'}",
                  "- 토큰: " + ("없음" if not t else f"입력 {t['input']:,} / 출력 {t['output']:,} / 합계 {t['total']:,}"),
                  f"- LangSmith 실행 id: {st.get('langsmith_run_id') or '없음'}",
                  f"- 판단 시각: {st.get('decided_at') or '-'}", "",
                  "입력 이벤트:", "", "```json", json.dumps(st["event"], ensure_ascii=False, indent=2), "```"]
    return "\n".join(lines) + "\n"


def load_records(out_dir: Path) -> list[dict]:
    recs = []
    for path in sorted(out_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("format") == RECORD_FORMAT:
            recs.append(data | {"_file": path.stem})
    return recs


def readme(out_dir: Path) -> str:
    recs = load_records(out_dir)
    modes = sorted({r["mode"] for r in recs})
    lines = ["# 실행 기록", "",
             "`scripts/make_run_records.py`가 자동으로 만든 파일입니다. 직접 고치지 마세요.", "",
             f"- 만든 시각: {_now()}", f"- 기록 {len(recs)}건, 모드: {', '.join(modes) or '-'}",
             "- 기록마다 새 임시 DB 스키마에서 실행하고 끝난 뒤 지움. 위치 좌표와 책표지 URL은 기록에서 뺌",
             "- 토큰은 판단 기록의 `tokens`(모델 답변의 usage_metadata 합)입니다. 사전 필터에서 끝난 판단은 모델을 부르지 않아 '없음'",
             ""]
    if "fake" in modes:
        lines += [f"> **주의** {FAKE_NOTE}", ""]
    lines += ["## 기록 목록", "",
              "| 번호 | 기록 | 결과 | 판단 | 모델 | 실행 시각 | 파일 |", "|---|---|---|---|---|---|---|"]
    for r in recs:
        decisions = " → ".join(_decision_text(s) for s in r["steps"]) or "실행 안 함"
        lines.append(f"| {r['number']} | {_cell(r['title'])} | {'일치' if r['match'] else '**불일치**'} | "
                     f"{_cell(decisions)} | {_cell(', '.join(r['models']) or '호출 없음')} | {r['executed_at']} | "
                     f"[{r['_file']}.md]({r['_file']}.md) |")
    lines += ["", "## 토큰 합계", "", "| 번호 | 기록 | 모델 판단 횟수 | 입력 | 출력 | 합계 |", "|---|---|---|---|---|---|"]
    for r in recs:
        t = r["tokens_total"]
        n = sum(1 for s in r["steps"] if s.get("stage") == "agent")
        lines.append(f"| {r['number']} | {_cell(r['title'])} | {n} | {_tok(t, 'input')} | {_tok(t, 'output')} | "
                     f"{_tok(t, 'total')} |")
    total = sum_tokens(r["tokens_total"] for r in recs)
    n_all = sum(1 for r in recs for s in r["steps"] if s.get("stage") == "agent")
    lines.append(f"| | **전체** | {n_all} | {_tok(total, 'input')} | {_tok(total, 'output')} | {_tok(total, 'total')} |")
    no_usage = [f"{r['number']}-{i}" for r in recs for i, s in enumerate(r["steps"], 1)
                if s.get("stage") == "agent" and not s.get("tokens")]
    if no_usage:
        lines += ["", f"- 모델을 불렀지만 토큰 값이 없는 단계: {', '.join(no_usage)} (합계에서 빠짐)"]
    return "\n".join(lines) + "\n"


def build_record(number: str, stem: str, title: str, result: dict, profile: dict, fake: bool, started: str) -> dict:
    steps = result.get("steps", [])
    checks = result.get("checks", [])
    rec = {
        "format": RECORD_FORMAT,
        "number": number, "kind": stem, "title": title,
        "mode": "fake" if fake else "real",
        "note": FAKE_NOTE if fake else REAL_NOTE,
        "executed_at": started,
        "intended": result.get("intended", ""),
        "match": bool(checks) and all(c["ok"] for c in checks),
        "checks": checks,
        "models": sorted({s["model"] for s in steps if s.get("model")}),
        "tokens_total": sum_tokens(s.get("tokens") for s in steps),
        "langsmith_run_ids": [s["langsmith_run_id"] for s in steps if s.get("langsmith_run_id")],
        "settings": settings_summary(profile),
        **{k: result[k] for k in ("scenario", "settings_change", "changed_settings", "notes") if result.get(k)},
        "events": strip_private(result.get("events", [])),
        "steps": steps,
    }
    return strip_private(rec)


def default_out(fake: bool) -> Path:
    if fake:
        return LOG_DIR / f"run_records_fake_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    return RECORDS_DIR


def run(fake: bool, out_dir: Path, only: list[str] | None = None, hold_scenario: Path = HOLD_SCENARIO) -> list[dict]:
    from nextbook import replay

    basic = {e["event_id"]: e for e in replay.load_scenario(BASIC_SCENARIO)}
    profile = cp.load_base_profile()
    ctx = {"basic": basic, "profile": profile, "fake": fake, "real": not fake, "hold_scenario": Path(hold_scenario)}
    all_events = list(basic.values())
    if Path(hold_scenario).exists():
        all_events += replay.load_scenario(hold_scenario)

    out_dir.mkdir(parents=True, exist_ok=True)
    records = []
    with (cp.offline(all_events) if fake else ExitStack()):
        for number, stem, title in KINDS:
            if only and number not in only:
                continue
            print(f"\n== {number} {title}")
            started = _now()
            result = RUNNERS[number](ctx)
            rec = build_record(number, stem, title, result, copy.deepcopy(profile), fake, started)
            (out_dir / f"{stem}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2, default=str),
                                                  encoding="utf-8")
            (out_dir / f"{stem}.md").write_text(to_markdown(rec), encoding="utf-8")
            for c in rec["checks"]:
                print(f"  {'일치' if c['ok'] else '불일치'}: {c['item']} — 의도 {c['expected']} / 실제 {c['actual']}")
            records.append(rec)
    (out_dir / "README.md").write_text(readme(out_dir), encoding="utf-8")
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="실행 기록 7종을 만든다 (Step 4-2)")
    parser.add_argument("--fake", action="store_true", help="GenericFakeChatModel로 실행 (외부 호출 없음, logs/에만 저장)")
    parser.add_argument("--out", type=Path, help="저장 폴더 (기본: 실제 모델 records/, --fake logs/run_records_fake_<시각>/)")
    parser.add_argument("--only", nargs="+", choices=[k[0] for k in KINDS], help="이 번호의 기록만 실행")
    parser.add_argument("--hold-scenario", type=Path, default=HOLD_SCENARIO, help="보류 기록에 쓸 시나리오")
    args = parser.parse_args(argv)

    out_dir = (args.out or default_out(args.fake)).resolve()
    if args.fake and out_dir.is_relative_to(RECORDS_DIR.resolve()):
        print("--fake 결과는 records/에 저장하지 않습니다. logs/ 아래 폴더를 쓰세요.", file=sys.stderr)
        return 2
    if args.fake:
        os.environ["LANGSMITH_TRACING"] = "false"  # 가짜 모델 실행은 추적에 남기지 않음

    records = run(args.fake, out_dir, args.only, args.hold_scenario)
    bad = [r for r in records if not r["match"]]
    print(f"\n저장: {_rel(out_dir)} (기록 {len(records)}건 + README.md)")
    print(FAKE_NOTE if args.fake else REAL_NOTE)
    if bad:
        print(f"불일치 {len(bad)}건: " + ", ".join(f"{r['number']} {r['title']}" for r in bad))
        return 1
    print("모두 의도대로")
    return 0


if __name__ == "__main__":
    sys.exit(main())
