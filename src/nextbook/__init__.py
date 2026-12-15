"""도서관 독서 비서 에이전트."""


def main() -> None:
    """골격 확인용: 예시 이벤트 하나로 에이전트를 실행한다. (`uv run nextbook`)"""
    from nextbook.agent import build_agent
    from nextbook.config import LLM_MODEL, tracing_enabled

    print(f"모델: {LLM_MODEL} / LangSmith 추적: {'켜짐' if tracing_enabled() else '꺼짐'}")
    agent = build_agent()
    event = "이벤트: 사용자 'sample'의 주 이용 도서관에 신착 도서 '파이썬으로 배우는 경제 데이터 분석'이 입고되었습니다."
    result = agent.invoke({"messages": [{"role": "user", "content": event}]})
    print(result["messages"][-1].content)
