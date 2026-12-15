"""Deep Agents 기반 도서관 독서 비서."""

from deepagents import create_deep_agent
from langchain.chat_models import init_chat_model

from nextbook.config import LLM_MODEL
from nextbook.judge import JUDGE_PROMPT
from nextbook.tools import READ_TOOLS

# 판단 기준은 judge.py 한 곳에서 관리한다 (구조화된 판단은 judge.build_judge_agent 사용)
SYSTEM_PROMPT = JUDGE_PROMPT


def build_agent():
    """도구와 시스템 프롬프트를 묶어 Deep Agent를 만든다."""
    model = init_chat_model(LLM_MODEL)
    return create_deep_agent(
        model=model,
        tools=READ_TOOLS,
        system_prompt=SYSTEM_PROMPT,
        name="nextbook",
    )
