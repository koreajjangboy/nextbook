"""도서관 독서 비서 에이전트."""


def main() -> None:
    """골격 확인용: 예시 이벤트 하나로 에이전트를 실행한다. (`uv run nextbook`)"""
    import sys

    # Windows 콘솔(cp949)에서 표시할 수 없는 문자(예: —)가 있어도 멈추지 않게 함
    sys.stdout.reconfigure(errors="replace")

    from nextbook.agent import build_agent
    from nextbook.config import LLM_MODEL, tracing_enabled

    print(f"모델: {LLM_MODEL} / LangSmith 추적: {'켜짐' if tracing_enabled() else '꺼짐'}")
    agent = build_agent()
    event = "이벤트: 사용자 'sample'의 주 이용 도서관에 신착 도서 '파이썬으로 배우는 경제 데이터 분석'이 입고되었습니다."
    result = agent.invoke({"messages": [{"role": "user", "content": event}]})
    # GPT 응답은 추론 블록과 텍스트 블록이 섞여 오므로 텍스트만 출력
    print(result["messages"][-1].text)
