"""PostgreSQL 연결과 마이그레이션.

연결 대상은 .env의 DATABASE_URL 하나로 정한다 (로컬 개발 → EC2 운영).
NEXTBOOK_DB_SCHEMA를 주면 그 스키마를 먼저 찾는다 (테스트를 실제 데이터와 분리할 때 사용).
"""

import os
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from nextbook.config import DATABASE_URL, SQL_DIR


class DatabaseNotConfigured(RuntimeError):
    """DATABASE_URL이 비어 있을 때."""


def _schema() -> str | None:
    return os.getenv("NEXTBOOK_DB_SCHEMA") or None


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    """트랜잭션 하나를 여는 연결. 블록이 정상 종료되면 커밋, 예외가 나면 롤백한다."""
    if not DATABASE_URL:
        raise DatabaseNotConfigured(".env에 DATABASE_URL을 설정하세요 (.env.example 참고)")
    schema = _schema()
    options = f"-c search_path={schema},public" if schema else ""
    with psycopg.connect(DATABASE_URL, row_factory=dict_row, options=options) as conn:
        yield conn


def migrate() -> list[str]:
    """sql/ 폴더의 마이그레이션 파일을 이름 순서대로 실행한다. 실행한 파일 이름을 돌려준다."""
    files = sorted(SQL_DIR.glob("*.sql"))
    with connect() as conn:
        schema = _schema()
        if schema:
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        for path in files:
            conn.execute(path.read_text(encoding="utf-8"))
    return [p.name for p in files]


if __name__ == "__main__":  # uv run python -m nextbook.db
    print("마이그레이션 완료:", ", ".join(migrate()))
