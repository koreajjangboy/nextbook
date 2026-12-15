"""Deep Agents 기반 도서관 독서 비서."""

from deepagents import create_deep_agent
from langchain.chat_models import init_chat_model

from nextbook.config import LLM_MODEL
from nextbook.tools import READ_TOOLS

SYSTEM_PROMPT = """당신은 사용자의 도서관 독서 비서 "다음책"입니다.
도서관에서 일어난 이벤트를 받으면, 먼저 읽기 도구로 사용자 프로필과 관련 정보를 확인한 뒤
개입(추천), 보류, 침묵 중 하나를 판단하고 그 근거를 밝힙니다.
- 이미 읽었거나 이미 알린 책이면 침묵합니다.
- 선호나 제외 조건과 맞지 않으면 보류합니다.
- 외부 행동(예약 안내, 메일 초안 등)은 사용자 승인 없이 실행하지 않습니다.
답변은 한국어로 합니다."""


def build_agent():
    """도구와 시스템 프롬프트를 묶어 Deep Agent를 만든다."""
    model = init_chat_model(LLM_MODEL)
    return create_deep_agent(
        model=model,
        tools=READ_TOOLS,
        system_prompt=SYSTEM_PROMPT,
        name="nextbook",
    )
