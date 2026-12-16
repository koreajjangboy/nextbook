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


def tracing_enabled() -> bool:
    """LangSmith 추적이 켜져 있고 키가 설정되어 있는지."""
    return os.getenv("LANGSMITH_TRACING", "").lower() == "true" and bool(
        os.getenv("LANGSMITH_API_KEY")
    )
