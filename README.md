# 다음책 (NextBook) — 도서관 독서 비서 에이전트

도서관 정보나루 데이터를 바탕으로 사용자의 선호와 목표에 맞을 때만 책을 알려주는 이벤트 기반 개인 에이전트입니다. (LangChain Deep Agents)

- 대회 정보와 콘셉트: [CONCEPT.md](CONCEPT.md)
- 개발 일정과 진행 상황: [plan.md](plan.md)

## 설치

[uv](https://docs.astral.sh/uv/)와 Python 3.14가 필요합니다.

```powershell
uv sync
Copy-Item .env.example .env   # 이후 .env에 API 키 입력
```

## 실행

```powershell
uv run nextbook                             # 예시 이벤트로 에이전트 실행
uv run python -m nextbook.detectors sample  # 실시간 감지기로 이벤트 만들기
uv run python -m nextbook.replay data/events/<시나리오>.json  # 저장된 이벤트 재생
uv run python -m nextbook.db                # DB 테이블 만들기·갱신 (마이그레이션)
uv run python -m nextbook.replay data/events/demo_basic.json --no-llm  # 예시 시나리오 (키 없이도 예시 캐시로 동작)
uv run python -m nextbook.library_store     # 도서관 목록 갱신 (월 1회 자동, 약 17번 호출. --cache: 받아 둔 응답으로만)
uv run streamlit run app/streamlit_app.py   # 화면 (준비 중)
```

## 폴더 구조

```
src/nextbook/        에이전트 코드 (config, tools, agent)
app/                 Streamlit 화면
data/profiles/       사용자 선호 프로필 (예시: sample.json)
data/events/         재생용 이벤트
data/cache/          API 응답 캐시 (커밋 안 함)
data/example_cache/  시연·재현용 예시 캐시 (커밋함, 책표지 URL 제외)
logs/                실행 기록
```

## 데이터 출처

도서 정보: 도서관 정보나루 (https://www.data4library.kr)
