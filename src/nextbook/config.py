"""환경 변수와 경로 설정."""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
PROFILE_DIR = DATA_DIR / "profiles"
EVENT_DIR = DATA_DIR / "events"
CACHE_DIR = DATA_DIR / "cache"
EXAMPLE_CACHE_DIR = DATA_DIR / "example_cache"  # 시연·재현용, 커밋함 (표지 URL 제외)
LOG_DIR = PROJECT_ROOT / "logs"

load_dotenv(PROJECT_ROOT / ".env")

LLM_MODEL = os.getenv("LLM_MODEL", "openai:gpt-6-luna")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
DATA4LIBRARY_API_KEY = os.getenv("DATA4LIBRARY_API_KEY", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
SQL_DIR = PROJECT_ROOT / "sql"


def _int_env(name: str, default: int, minimum: int) -> int:
    """정수 환경 변수. 비었으면 기본값, 숫자가 아니거나 minimum보다 작으면 ValueError."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    value = int(raw)
    if value < minimum:
        raise ValueError(f"{name}은 {minimum} 이상이어야 함: {raw!r}")
    return value


# 신착 실시간 감지 (Step 4-3 사전 조건). 실행할 때마다 환경 변수를 다시 읽는다.
def live_arrivals_enabled() -> bool:
    """NEXTBOOK_LIVE_ARRIVALS가 켜져 있는지 (기본 꺼짐). 꺼져 있으면 신착 API를 부르지 않는다."""
    return os.getenv("NEXTBOOK_LIVE_ARRIVALS", "").strip().lower() in ("1", "true", "yes", "on")


def arrival_max_pages() -> int:
    """도서관 한 곳, 한 달 신착을 최대 몇 쪽(쪽당 10건)까지 받을지. NEXTBOOK_ARRIVAL_MAX_PAGES, 기본 3."""
    return _int_env("NEXTBOOK_ARRIVAL_MAX_PAGES", 3, minimum=1)


def daily_judge_limit() -> int:
    """신착을 하루(KST)에 몇 권까지 LLM으로 판단할지. NEXTBOOK_DAILY_JUDGE_LIMIT, 기본 10.
    넘친 책은 대기로 남겨 다음 날 먼저 처리한다. 0이면 판단하지 않고 모두 대기."""
    return _int_env("NEXTBOOK_DAILY_JUDGE_LIMIT", 10, minimum=0)


def tracing_enabled() -> bool:
    """LangSmith 추적이 켜져 있고 키가 설정되어 있는지."""
    return os.getenv("LANGSMITH_TRACING", "").lower() == "true" and bool(
        os.getenv("LANGSMITH_API_KEY")
    )
