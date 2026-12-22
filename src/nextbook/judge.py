"""Step 2-3: 에이전트 판단 (개입 / 묶음 / 보류 / 침묵)과 근거 기록.

사전 필터를 통과한 이벤트만 여기로 온다.
1. 에이전트가 읽기 도구로 근거를 모아 정해진 형식(Judgment)으로 답한다.
2. 코드가 알림 강도에 따라 '지금 알림(act)'과 '이번 주 묶음(digest)'을 나눈다.
   - 급한 건(놓치면 손해: 대출 가능해진 찜한 책, 반납 기한 등)은 강도와 상관없이 바로 알림
   - 반납 기한은 모델이 급하지 않다고 해도 급한 건으로 다룬다 (ALWAYS_URGENT)
   - 급하지 않은 추천은 '적극'일 때만 바로 알리고, '조용'·'보통'이면 이번 주 묶음으로 모음
3. 알리는 결정(개입·묶음)이면 추천 카드를 만든다 (cards.py, Step 2-4).
   에이전트가 외부 행동을 제안하면 실행하지 않고 승인 요청으로 남긴다 (actions.py, Step 2-5).
4. 결정, 근거, 확인한 사실, 호출한 도구, 카드, 토큰 사용량, LangSmith 실행 id를 판단 기록(decisions)에 남긴다.
"""

import json
import uuid
from dataclasses import dataclass
from typing import Callable, Literal

from pydantic import BaseModel, Field

from nextbook import actions, cards, history_store, profile_store
from nextbook.config import LLM_MODEL
from nextbook.events import Event, now_iso


class Judgment(BaseModel):
    """에이전트가 내는 판단. 알림 강도에 따른 묶음 처리는 코드가 한다."""

    decision: Literal["act", "hold", "silent"] = Field(
        description="act: 사용자에게 알릴 가치가 있음 / hold: 관련은 있지만 지금은 알리지 않고 알림함에만 둠 "
                    "/ silent: 알릴 이유가 없음")
    urgent: bool = Field(
        description="지금 알리지 않으면 기회를 놓치는가 (대출 가능해진 찜한 책, 반납 기한 임박 등). act일 때만 의미 있음")
    reason: str = Field(description="사용자에게 보여 줄 판단 이유, 한국어 한두 문장")
    evidence: list[str] = Field(
        description="도구로 확인한 사실 목록 (예: '선호 주제 KDC 3에 해당', '중앙도서관 대출 가능')")
    proposed_action: Literal["none", "reservation_guide", "email_draft", "kakao_message"] = Field(
        default="none",
        description="act일 때 사용자에게 제안할 외부 행동. 실행하지 않고 제안만 하며, 실행은 사용자 승인 뒤에 시스템이 한다")


JUDGE_PROMPT = """당신은 사용자의 도서관 독서 비서 "다음책"입니다.
도서관에서 일어난 이벤트 하나를 받아, 이 사용자에게 알릴지 판단합니다.

## 원칙
- 조급하게 만들지 않습니다. 알릴 이유가 분명할 때만 알립니다.
- 판단 전에 반드시 읽기 도구로 근거를 확인합니다. 추측으로 판단하지 않습니다.
  - 먼저 get_user_profile로 선호 주제(KDC), 관심 키워드, 제외 조건, 알림 강도, 읽은 책·찜한 책을 확인합니다.
  - 책 정보가 부족하면 get_book_detail로 주제분류와 책소개를 확인합니다.
  - 지금 빌릴 수 있는지 중요하면 check_book_availability로 프로필의 주 이용 도서관을 우선순위 순서대로 확인하고,
    주 이용 도서관 어디에서도 빌릴 수 없을 때만 find_nearby_available을 씁니다.
  - 찜한 책 대출 가능(wishlist_available) 이벤트의 payload loan_available은 감지기가 방금 확인한 사실입니다.
    다시 조회하지 않아도 되고, 다시 조회가 실패해도 이 사실을 근거로 씁니다.
    payload에 available_libraries가 있으면 지금 빌릴 수 있는 주 이용 도서관 전부입니다. 여러 곳이면 reason에 모두 적습니다.
  - get_history로 이 책을 이미 알렸는지, 최근 알림이 많은지 확인합니다.
- 사용자 승인 없이 외부 행동(예약, 메일 발송 등)을 하지 않습니다. 필요하면 proposed_action으로 제안만 합니다.

## 결정 기준
- act: 선호 주제·관심 키워드와 분명히 맞고, 알릴 실익이 있음.
  반납 기한 임박, 찜한 책 대출 가능은 사용자 자신의 일이라 보통 act입니다.
  다 읽음(finished_reading)은 다 읽은 책이 선호 주제(KDC)·관심 키워드로 이어져 다음에 읽을 책을 권할 수 있으면
  act(급하지 않음, 이번 주 묶음 대상), 선호 주제·관심 키워드와 이어지지 않으면 silent입니다.
  선호 주제·관심 키워드와 분명히 맞는데 주 이용 도서관 어디에서도 지금 빌릴 수 없는 책(찜한 책이 아닌 신착·인기 순위 등)도
  act이고, proposed_action은 reservation_guide(예약 안내)입니다. 대출 중이라는 이유로 hold하지 않습니다.
- '분명히 맞음'은 주제분류(KDC 첫 자리)가 선호 주제이거나, 관심 키워드가 책의 중심 주제일 때입니다.
- hold: 선호 주제·관심 키워드와 이어지는 부분이 있지만 책의 중심은 아님(일부만 겹침), 또는 책 정보가 부족해 판단하기 어려움.
  예: 주제분류는 선호 주제가 아닌데, 책소개에 관심 키워드나 그와 바로 이어지는 말
  (인공지능 → 딥러닝·머신러닝, 데이터 → 통계·빅데이터)이 활용 사례·소재·배경으로만 나오는 책.
  이런 책은 act도 silent도 아니라 hold입니다. 알리지 않고 알림함에만 두어 사용자가 원할 때 볼 수 있게 합니다.
  지금 빌릴 수 있는지는 hold의 이유가 아닙니다.
- silent: 선호 주제·관심 키워드와 이어지는 부분이 전혀 없거나, 제외 조건에 해당하거나, 이미 알린 책이라 알릴 이유가 없음.
  관심과 이어지는 부분이 조금이라도 있는데 '중심 주제가 아니라 관련성이 낮다'는 이유라면 silent가 아니라 hold입니다.
- urgent: act일 때, 지금 알리지 않으면 기회를 놓치는 경우만 true (대출 가능해진 찜한 책, 반납 기한, 인기 급상승으로 곧 대출될 책).
  반납 기한(due_soon)은 며칠 남았든 항상 true, 일반 신착 추천은 false입니다.

## 외부 행동 제안 (proposed_action)
- 제안만 합니다. 사용자가 승인해야 실행됩니다. 꼭 도움이 될 때만 제안하고, 애매하면 none입니다.
- reservation_guide(예약 안내): act이고 사용자가 이 책을 빌리고 싶어 할 근거가 분명할 때
  (찜한 책이 대출 가능해짐, 선호 주제·관심 키워드와 강하게 맞는데 대출 중이라 예약이 필요함).
- email_draft(메일 초안): act이고 내용을 따로 저장해 두면 좋을 때 (반납 기한 안내 등).
- kakao_message(카톡 알림): act이고 urgent라 휴대폰으로 바로 알아야 할 때 (찜한 책 대출 가능, 반납 기한 D-1 등).
- hold·silent이면 항상 none입니다.

## 답변
- reason은 사용자에게 그대로 보여 줄 한국어 한두 문장입니다. 책 제목과 핵심 근거를 담습니다.
- 지금 빌릴 수 없는 책을 알릴 때는 reason에 대출 중(또는 미소장)이라는 사실과 예약을 권하는 말을 함께 씁니다.
- reason의 표현은 decision과 맞춥니다. silent이면 '보류', hold이면 '알림을 생략'처럼 다른 결정으로 읽히는 말을 쓰지 않습니다.
- evidence에는 도구로 확인한 사실만 적습니다.
- 도서관을 안내할 때는 도구로 확인한 도서관과 대출 상태를 그대로 씁니다. 알림 카드도 같은 조회 결과로 만들어집니다."""


@dataclass(frozen=True)
class Outcome:
    decision: str        # 최종 결정: act / digest / hold / silent
    judgment: Judgment   # 에이전트 판단 원본
    decision_id: int     # 판단 기록 id
    run_id: str          # LangSmith 실행 id
    card: dict | None = None  # 알리는 결정일 때만
    action: dict | None = None  # 외부 행동 제안: {approval_id, status, ...}


# 기한이 있어 묶음으로 미루면 안 되는 이벤트. 알리기로 했으면 모델의 urgent와 상관없이 바로 알린다
# (12/17 실제 모델이 반납 D-3을 급하지 않다고 보아 이번 주 묶음에 들어간 적이 있음)
ALWAYS_URGENT = ("due_soon",)


def is_urgent(event_type: str, judgment: Judgment) -> bool:
    return judgment.urgent or (judgment.decision == "act" and event_type in ALWAYS_URGENT)


def final_decision(event_type: str, judgment: Judgment, alert_level: str) -> str:
    """이벤트 종류, 에이전트 판단, 알림 강도로 최종 결정을 정한다."""
    if judgment.decision != "act":
        return judgment.decision
    if is_urgent(event_type, judgment) or alert_level == "active":
        return "act"
    return "digest"  # 급하지 않은 추천은 이번 주 묶음으로


def build_judge_agent(model=None):
    """판단용 에이전트. model을 주지 않으면 설정의 LLM을 쓴다 (테스트에서는 가짜 모델을 넣는다)."""
    from deepagents import create_deep_agent
    from langchain.agents.structured_output import ToolStrategy
    from langchain.chat_models import init_chat_model

    from nextbook.tools import READ_TOOLS

    return create_deep_agent(
        model=model or init_chat_model(LLM_MODEL),
        tools=READ_TOOLS,
        system_prompt=JUDGE_PROMPT,
        response_format=ToolStrategy(Judgment),
        name="nextbook-judge",
    )


def event_message(event: Event) -> str:
    """에이전트에게 넘길 이벤트 설명."""
    body = {
        "event_id": event.event_id,
        "user_id": event.user_id,
        "type": event.type,
        "occurred_at": event.occurred_at,
        "payload": event.payload,
    }
    return (f"오늘: {now_iso()[:10]}\n"
            f"다음 이벤트를 판단하세요. 도구를 부를 때 user_id는 '{event.user_id}'입니다.\n"
            f"```json\n{json.dumps(body, ensure_ascii=False, indent=2)}\n```")


def _tools_called(messages) -> list[str]:
    names = []
    for m in messages:
        for call in getattr(m, "tool_calls", None) or []:
            if call["name"] != "Judgment":
                names.append(call["name"])
    return names


def checked_availability(messages, isbn13: str) -> dict:
    """에이전트가 이 책에 대해 도구로 확인한 대출 사실을 모은다. 카드가 같은 사실로 도서관을 고르게 하려고 쓴다.
    {"main": {lib_code: {"has_book", "loan_available"}}, "nearby": [소장 도서관...] 또는 None}
    조회 실패('조회 실패: ...' 문자열)처럼 JSON이 아닌 결과는 확인한 사실로 치지 않는다."""
    calls = {}
    for m in messages:
        for call in getattr(m, "tool_calls", None) or []:
            calls[call.get("id")] = call
    main: dict[str, dict] = {}
    near = None
    for m in messages:
        if getattr(m, "type", None) != "tool":
            continue
        call = calls.get(getattr(m, "tool_call_id", None))
        if not call or (call.get("args") or {}).get("isbn13") != isbn13:
            continue
        try:
            data = json.loads(m.content) if isinstance(m.content, str) else None
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        if call["name"] == "check_book_availability" and data.get("has_book") is not None:
            main[str(data.get("lib_code") or call["args"].get("lib_code"))] = {
                "has_book": data["has_book"], "loan_available": data.get("loan_available")}
        elif call["name"] == "find_nearby_available" and isinstance(data.get("holding"), list):
            near = data["holding"]
    return {"main": main, "nearby": near}


def _safe_checked(messages, isbn13: str) -> dict | None:
    try:
        return checked_availability(messages, isbn13)
    except Exception:  # 추출이 실패하면 카드는 예전처럼 코드가 직접 조회한다
        return None


def token_usage(messages) -> dict | None:
    """에이전트가 이번 판단에서 쓴 토큰: 모델 답변(AIMessage)의 usage_metadata를 모두 더한다.
    usage_metadata가 있는 답변이 하나도 없으면 None. 서브에이전트(task 도구) 안의 호출은 여기 들어오지 않는다."""
    total = {"input": 0, "output": 0, "total": 0}
    found = False
    for m in messages:
        if getattr(m, "type", None) != "ai":
            continue
        usage = getattr(m, "usage_metadata", None)
        if not usage:
            continue
        found = True
        total["input"] += int(usage.get("input_tokens") or 0)
        total["output"] += int(usage.get("output_tokens") or 0)
        total["total"] += int(usage.get("total_tokens") or 0)
    return total if found else None


def _safe_token_usage(messages) -> dict | None:
    """토큰 집계가 실패해도 판단과 기록에는 영향을 주지 않는다."""
    try:
        return token_usage(messages)
    except Exception:
        return None


class JudgeError(RuntimeError):
    """에이전트가 다시 물어도 판단 결과(Judgment)를 내지 않음."""


JUDGE_ATTEMPTS = 2  # 판단 결과 없이 끝나면 한 번 더 묻는다


def _invoke(event: Event, agent) -> tuple[str, dict]:
    """에이전트에 묻고 (LangSmith 실행 id, 결과)를 돌려준다.
    모델이 판단 결과 도구를 부르지 않고 끝나면(structured_response 없음, 12/18 실제 모델에서 한 번 있었음)
    새 실행으로 한 번 더 묻는다. 그래도 없으면 JudgeError — 재생은 이 이벤트를 처리 완료로 표시하지 않아 다음에 다시 판단한다."""
    for attempt in range(1, JUDGE_ATTEMPTS + 1):
        run_id = str(uuid.uuid4())
        config = {
            "run_id": run_id,
            "run_name": f"judge:{event.type}",
            "tags": ["judge", event.type, event.source] + (["retry"] if attempt > 1 else []),
            "metadata": {"event_id": event.event_id, "user_id": event.user_id,
                         "isbn13": event.isbn13, "lib_code": event.lib_code, "attempt": attempt},
        }
        result = agent.invoke({"messages": [{"role": "user", "content": event_message(event)}]}, config=config)
        if result.get("structured_response") is not None:
            return run_id, result
    raise JudgeError(f"{event.event_id}: 에이전트가 {JUDGE_ATTEMPTS}번 모두 판단 결과를 내지 않음")


def judge(event: Event, agent) -> Outcome:
    """이벤트 하나를 판단하고 기록한다."""
    run_id, result = _invoke(event, agent)
    judgment: Judgment = result["structured_response"]

    profile = profile_store.load_profile(event.user_id) or {}
    alert_level = profile.get("alert_level", "normal")
    decision = final_decision(event.type, judgment, alert_level)
    card, card_error = None, None
    checked = _safe_checked(result["messages"], event.isbn13)
    if decision in history_store.NOTIFIED:
        try:
            # 카드 도서관은 에이전트가 확인한 사실에서 먼저 고른다 (이유 문장과 같은 도서관)
            card = cards.build_card(event, judgment.reason, judgment.evidence, profile, checked)
        except Exception as e:  # 카드를 못 만들어도 판단 기록은 남긴다
            card_error = f"{type(e).__name__}: {e}"
    decision_id = history_store.record_decision(
        event.user_id, event.type, decision, judgment.reason,
        event_id=event.event_id, isbn13=event.isbn13, lib_code=event.lib_code,
        detail={
            "stage": "agent",
            "agent_decision": judgment.decision,
            "urgent": is_urgent(event.type, judgment),
            "alert_level": alert_level,
            "evidence": judgment.evidence,
            "proposed_action": judgment.proposed_action,
            "tools_called": _tools_called(result["messages"]),
            "checked_availability": checked,  # 에이전트가 도구로 확인한 대출 사실 (카드 도서관의 근거)
            "model": LLM_MODEL,
            "tokens": _safe_token_usage(result["messages"]),  # {input, output, total} 또는 None
            "langsmith_run_id": run_id,
            **({"card": card} if card else {}),
            **({"card_error": card_error} if card_error else {}),
        },
    )
    action = None
    if card and judgment.proposed_action != "none":
        # 외부 행동은 실행하지 않고 승인 요청으로 남긴다 (Step 2-5)
        action = actions.propose(event, judgment.proposed_action, card, profile, decision_id, judgment.reason)
    return Outcome(decision, judgment, decision_id, run_id, card, action)


LABELS = {"act": "개입", "digest": "묶음", "hold": "보류", "silent": "침묵"}


def make_handler(agent=None) -> Callable[[Event], Outcome]:
    """처리 흐름(replay.process)에 끼우는 처리기. 에이전트는 처음 쓸 때 한 번만 만든다."""
    holder = {"agent": agent}

    def handler(event: Event) -> Outcome:
        if holder["agent"] is None:
            holder["agent"] = build_judge_agent()
        outcome = judge(event, holder["agent"])
        if outcome.card:
            print(f"  [{event.type}] {LABELS[outcome.decision]}: {cards.format_card(outcome.card)}")
        else:
            print(f"  [{event.type}] {LABELS[outcome.decision]}: {outcome.judgment.reason}")
        if outcome.action:
            label = actions.ACTIONS[outcome.judgment.proposed_action]
            status = outcome.action["status"]
            if status == "skipped":
                print(f"      외부 행동 제안: {label} → 요청 안 만듦 ({outcome.action['reason']})")
            else:
                state = "승인 대기" if status == "pending" else "자동 실행"
                print(f"      외부 행동 제안: {label} → {state} (#{outcome.action['approval_id']})")
        return outcome

    return handler
