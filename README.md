# 다음책 (NextBook) — 도서관 독서 비서 에이전트

도서관 정보나루 데이터를 바탕으로, 사용자의 관심 주제와 선호에 맞을 때만 책을 알려 주는 이벤트 기반 개인 에이전트입니다. (LangChain Deep Agents)

- 이벤트(신착 입고, 찜한 책 대출 가능, 반납 기한, 인기 순위 변화, 다 읽음)가 들어오면 **사전 필터(코드)** 가 이미 읽은 책·제외 조건·거절한 책·반복 알림을 먼저 걸러 침묵시키고, 남은 이벤트만 **에이전트(LLM)** 가 읽기 전용 도구로 근거를 모아 개입 / 묶음 / 보류 / 침묵을 정합니다.
- 바로 알릴 책은 대출 가능한 도서관이 붙은 카드로 알림함에 쌓이고, 메일 알림·카톡 알림 같은 외부 행동은 **사용자가 환경설정에서 미리 허락한 것만** 실행됩니다.
- 대회 정보와 콘셉트: [CONCEPT.md](CONCEPT.md) / 개발 일정과 진행 상황: [plan.md](plan.md)

### 대회 제출

**팀명: code-jb.dev**

본 산출물은 LangChain KR(랭체인코리아)이 주최하고 AIFactory(인공지능팩토리)가 주관하는 “2026 LangChain Personal Agent Hackathon”에 제출하기 위해 작성했습니다.

| 항목 | 내용 |
|---|---|
| 대회 | [2026 LangChain Personal Agent Hackathon](https://aifactory.space/ko/competitions/9326) (LangChain Community 공식 행사) |
| 주최·주관·후원 | LangChain KR(랭체인코리아), AIFactory(인공지능팩토리), 한빛앤, Braincrew |
| 작품명 | 다음책 (NextBook) — 도서관 독서 비서 에이전트 |
| 사용자 | 단골 공공도서관 몇 곳을 이용하며, 매번 찾아보지 않아도 관심 주제의 새 책과 빌릴 수 있는 때를 놓치고 싶지 않은 사람 |
| 구현 내용 | 도서관 이벤트(신착·찜한 책 대출 가능·반납 기한·인기 순위·다 읽음)를 사용자 설정과 비교해, 알릴 이유가 분명할 때만 책 카드로 알리고 외부 행동은 사용자가 미리 허락한 것만 실행 (판단 근거는 모두 기록) |

제출 자료

| 자료 | 위치 |
|---|---|
| 바로 써 보기 | <https://nextbook.code-jb.dev> (설치 없이 브라우저에서 열림) |
| 실행 기록 7건 (개입·보류·침묵·승인 거절·설정 변경·승인과 실행·중복과 해결 건) | [records/README.md](records/README.md) — 실제 모델(gpt-6-luna) 실행, 판단 7번 합계 82,735토큰 |
| 예제 데이터 | 사용자 [data/profiles/demo.json](data/profiles/demo.json), 이벤트 [data/events/demo_basic.json](data/events/demo_basic.json)·[data/events/demo_hold.json](data/events/demo_hold.json), 정보나루 예시 응답 `data/example_cache/` |
| 실행 방법 | 이 문서의 [설치](#설치)부터 [화면 실행](#화면-실행)까지 (API 키 없이 재현하는 절차 포함) |
| Deep Agents 구성·단계 | [CONCEPT.md](CONCEPT.md) 2장 ④ '에이전트 구성', 판단 프롬프트와 도구 `src/nextbook/judge.py`·`src/nextbook/tools.py` |
| 알려진 한계 | 이 문서의 [알려진 한계](#알려진-한계) |
| 설명서(10쪽)·시연 영상(2분 50초) | 대회 페이지에 제출. 영상에서 실제인 것과 가상인 것은 [알려진 한계](#알려진-한계)에 적음 |

### 키 없이 되는 것과 키가 필요한 것

| 하는 일 | 필요한 것 |
|---|---|
| DB 준비, 도서관 목록 만들기(`--cache`), 예시 시나리오 재생(`--no-llm`), 화면 | Docker(또는 PostgreSQL 18 + pgvector)만. **API 키 없음** |
| 에이전트 판단(`--no-llm` 없이 재생), 실행 기록 만들기, 개인화 비교 | `OPENAI_API_KEY` |
| 판단 과정 추적 | `LANGSMITH_API_KEY` (없으면 `LANGSMITH_TRACING=false`) |
| 새 책·다른 도서관 조회, 도서 검색 화면, 실시간 감지기 | `DATA4LIBRARY_API_KEY` (도서관 정보나루 인증키) |

키 없이 재현할 때 정보나루 응답은 저장소에 커밋된 예시 캐시(`data/example_cache/`)에서 읽습니다. 네트워크 호출은 하지 않습니다.

## 준비물

- **Git**
- **[uv](https://docs.astral.sh/uv/)** — Python 3.14와 패키지를 설치합니다. 컴퓨터에 Python 3.14가 없으면 `uv sync`가 받아 옵니다.
- **Docker** (Docker Desktop 또는 Docker Engine + Compose v2) — pgvector가 들어 있는 PostgreSQL 18을 띄웁니다. 이미 PostgreSQL 18과 pgvector를 설치해 두었다면 Docker 없이 그 DB를 써도 됩니다.
- (선택) OpenAI API 키, LangSmith API 키, 도서관 정보나루 인증키 — 위 표 참고

uv 설치:

```powershell
# Windows PowerShell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## 설치

저장소를 받은 폴더(이 README가 있는 곳)에서 실행합니다. 아래 명령은 모두 이 폴더 기준입니다.

```powershell
# Windows PowerShell
uv sync
Copy-Item .env.example .env
```

```bash
# macOS / Linux
uv sync
cp .env.example .env
```

`.env.example`의 기본값은 **키 없이 재현하는 설정**입니다. 그대로 복사하면 됩니다.

- `DATABASE_URL=postgresql://nextbook:nextbook@127.0.0.1:15432/nextbook` — 아래 Docker DB 주소
- `DATA4LIBRARY_MODE=cache` — 정보나루를 호출하지 않고 저장된 응답(`data/cache/` → 없으면 `data/example_cache/`)만 씀
- `LANGSMITH_TRACING=false` — LangSmith 추적 끔
- `OPENAI_API_KEY`, `LANGSMITH_API_KEY`, `DATA4LIBRARY_API_KEY` — 비어 있음. 키가 있으면 `.env`에 채웁니다. 예시 문자열 같은 가짜 값을 넣으면 키가 있는 것으로 보고 호출을 시도하므로, 쓰지 않는 키는 비워 두세요.

API 키는 `.env`에만 넣습니다. `.env`는 `.gitignore`에 있어 커밋되지 않습니다.

## Docker DB

[compose.yaml](compose.yaml)이 pgvector가 들어 있는 PostgreSQL 18(`pgvector/pgvector:pg18`)을 띄웁니다. 명령은 Windows PowerShell과 macOS/Linux가 같습니다.

```bash
docker compose up -d     # 시작 (처음에는 이미지를 받음)
docker compose ps        # STATUS가 healthy가 될 때까지 기다림
```

- 접속 주소: `127.0.0.1:15432`, 사용자·비밀번호·DB 이름 모두 `nextbook` (로컬 재현용). `.env.example`의 `DATABASE_URL`과 같습니다.
- 호스트 포트는 **15432**입니다. 이미 설치된 PostgreSQL이 흔히 쓰는 5432·5433과 겹치지 않게 했고, `127.0.0.1`에만 열어 다른 컴퓨터에서는 접속할 수 없습니다. 15432도 쓰고 있다면 `compose.yaml`의 `"127.0.0.1:15432:5432"` 앞쪽 숫자와 `.env`의 `DATABASE_URL` 포트를 함께 바꿉니다.
- 데이터는 Docker 볼륨 `nextbook_pgdata`에 남습니다. PostgreSQL 18 이미지는 데이터 폴더가 `/var/lib/postgresql/18/docker`로 바뀌어서 볼륨을 `/var/lib/postgresql`에 붙였습니다 (예전 방식인 `/var/lib/postgresql/data`에 붙이면 안 됨).
- 멈추기: `docker compose down` / 데이터까지 지우고 처음부터: `docker compose down -v`

> Docker 없이 직접 설치한 PostgreSQL 18 + pgvector를 쓸 때는 `nextbook` DB를 만들고, `.env`의 `DATABASE_URL`을 그 DB 주소로 바꾼 뒤 다음 단계로 갑니다. 마이그레이션이 `CREATE EXTENSION vector`를 실행하므로 확장을 만들 권한이 있는 사용자여야 합니다.

## 마이그레이션

`sql/` 폴더의 파일(`001_init.sql`, `002_libraries.sql`, `003_seen_arrivals.sql`, `004_library_arrival_support.sql`)을 이름 순서대로 실행해 테이블을 만듭니다. 여러 번 실행해도 안전합니다.

```bash
uv run python -m nextbook.db
```

성공하면 `마이그레이션 완료: 001_init.sql, 002_libraries.sql, 003_seen_arrivals.sql, 004_library_arrival_support.sql`이 출력됩니다.

만들어지는 테이블: `profiles`(선호 프로필), `decisions`(판단 기록), `approvals`(승인 요청), `processed_events`(이미 처리한 이벤트), `availability_snapshots`(찜한 책 대출 상태), `libraries`(전국 도서관 목록), `seen_arrivals`(실시간 감지기가 이미 본 신착), `library_arrival_support`(도서관이 정보나루에 신착 정보를 주는지. 주 이용 도서관을 등록할 때 한 번 확인해 남김). pgvector 확장도 이때 켜집니다.

## 도서관 목록 (--cache)

주 이용 도서관 검색, 근처 도서관 찾기, 지도에 쓰는 전국 도서관 목록을 DB `libraries` 테이블에 넣습니다. `--cache`는 정보나루를 호출하지 않고 저장된 응답(예시 캐시에 커밋된 전국 목록)만으로 만듭니다.

```bash
uv run python -m nextbook.library_store --cache
```

성공하면 `도서관 1641곳 저장`이 출력됩니다 (예시 캐시는 2026-12-16에 받은 목록). 이 명령은 마이그레이션도 함께 실행합니다.

- `--cache` 없이 실행하면 정보나루에서 전국 목록을 새로 받습니다 (인증키 필요, 약 17번 호출).
- 화면·에이전트 도구·감지기는 DB에 있는 목록을 그대로 쓰고 **갱신하지 않습니다** (갱신은 몇 분 걸려, 쓰는 도중에 멈추지 않게). 목록이 아예 비어 있으면 오류 대신 "도서관 목록이 없습니다. uv run python -m nextbook.library_store를 실행하세요"라고 안내하므로, 위 명령으로 먼저 만들어 두세요.
- 갱신은 트랜잭션 하나라, 갱신 도중에 앱이 읽어도 목록이 비거나 반쯤 바뀐 상태는 보이지 않습니다 (끝날 때까지 이전 목록).

### 밤 갱신 (--if-stale, 선택)

도서관 목록은 사용자가 쓰지 않는 밤 11시~12시(KST)에만 갱신합니다. 아래 명령을 스케줄러에 매일 23:00로 등록하세요.

```bash
uv run python -m nextbook.library_store --if-stale
```

- 마지막 갱신에서 30일이 지났을 때(또는 목록이 비었을 때)만 갱신하고, 아니면 정보나루를 부르지 않고 끝납니다.
- 결과는 `logs/library_sync.log`에 한 줄씩 남습니다. 예: `2026-12-17 23:00:01 KST  건너뜀: 마지막 갱신 2026-12-16 (1일 전, 30일 안)`, `… KST  갱신: 마지막 갱신 2026-11-16 → 1641곳 저장 (정보나루 호출)`, 실패면 `… KST  실패: … 이전 목록 유지 (…)`와 종료 코드 1.
- 키가 없거나 `DATA4LIBRARY_MODE=cache`이면 `--cache`처럼 호출 없이 저장된 응답으로 만듭니다.

Windows 작업 스케줄러 (PowerShell, 프로젝트 폴더에서 실행. 지금 로그인한 사용자로, 로그인해 있을 때 PC 시각 23:00에 실행. PC 시간대가 KST가 아니면 `-At`을 바꿉니다):

```powershell
$action = New-ScheduledTaskAction -Execute (Get-Command uv).Source -Argument "run python -m nextbook.library_store --if-stale" -WorkingDirectory $PWD
Register-ScheduledTask -TaskName "nextbook-library-sync" -Action $action -Trigger (New-ScheduledTaskTrigger -Daily -At 23:00)
Start-ScheduledTask -TaskName "nextbook-library-sync"   # 바로 한 번 돌려 로그 확인 (선택)
Unregister-ScheduledTask -TaskName "nextbook-library-sync" -Confirm:$false   # 지울 때
```

macOS/Linux·EC2 (cron, `crontab -e`에 한 줄. `/path/to/personal-rag`는 프로젝트 폴더, `uv`가 PATH에 없으면 `which uv`의 전체 경로):

```bash
0 23 * * * cd /path/to/personal-rag && uv run python -m nextbook.library_store --if-stale
```

- cron은 서버 시간대로 돕니다. EC2처럼 서버 시간대가 UTC면(`date`로 확인) KST 23:00은 `0 14 * * *`로 적습니다.

## 예시 재생

예시 사용자 `demo`([data/profiles/demo.json](data/profiles/demo.json))와 이벤트 5종 7건([data/events/demo_basic.json](data/events/demo_basic.json))으로 처리 흐름을 재생합니다. 프로필이 DB에 없으면 이 파일로 자동으로 만듭니다.

### 키 없이: 사전 필터까지 (`--no-llm`)

```bash
uv run python -m nextbook.replay data/events/demo_basic.json --no-llm
```

- 7건을 시간 순서대로 처리합니다. 이미 읽은 책의 신착 1건은 사전 필터에서 `침묵 (already_read)`로 기록되고, 나머지 6건은 LLM에 넘길 이벤트로 한 줄씩 출력됩니다. LLM·정보나루 호출은 없습니다.
- 마지막 줄: `처리 7건, 중복 건너뜀 0건, 형식 오류 0건`
- 같은 명령을 다시 실행하면 `처리 0건, 중복 건너뜀 7건` — 이미 처리한 이벤트는 두 번 처리하지 않습니다. 처음부터 다시 하려면 `--reset`을 붙입니다.

### OpenAI 키가 있으면: 에이전트 판단

`.env`에 `OPENAI_API_KEY`를 채운 뒤 `--no-llm` 없이 재생합니다. 위에서 `--no-llm`으로 이미 처리했으므로 `--reset`을 붙입니다.

```bash
uv run python -m nextbook.replay data/events/demo_basic.json --reset
```

- 사전 필터를 통과한 6건을 에이전트(`LLM_MODEL`, 기본 `openai:gpt-6-luna`)가 판단합니다. 의도한 결정은 시나리오 파일의 `expected`에 적혀 있습니다. 모델 판단은 실행마다 조금 달라질 수 있습니다.
- `DATA4LIBRARY_MODE=cache`이면 에이전트 도구의 정보나루 조회도 예시 캐시에서 읽습니다.
- 판단 결과 확인: `uv run python -m nextbook.cards demo`(이번 주 묶음), `uv run python -m nextbook.actions list demo`(허락하지 않아 실행하지 않고 남겨 둔 외부 행동 제안). 바로 알린 책과 이번 주 묶음은 화면의 알림함에서도 볼 수 있습니다.

### LangSmith 추적 켜고 끄기

- 키가 있으면 `.env`에서 `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`를 채웁니다. `LANGSMITH_ENDPOINT`는 계정 지역에 맞춥니다 (기본값은 아시아 `https://apac.api.smith.langchain.com`, 미국은 `https://api.smith.langchain.com`).
- **키가 없으면** `.env`에서 `LANGSMITH_TRACING=false`로 둡니다 (`.env.example` 기본값). 한 번만 끄고 싶으면 실행하기 전에 환경 변수로 덮어씁니다. 환경 변수가 `.env`보다 우선합니다.

```powershell
# Windows PowerShell (지금 창에서만)
$env:LANGSMITH_TRACING = "false"
uv run python -m nextbook.replay data/events/demo_basic.json --reset
```

```bash
# macOS / Linux (이 명령에만)
LANGSMITH_TRACING=false uv run python -m nextbook.replay data/events/demo_basic.json --reset
```

## 화면 실행

```bash
uv run streamlit run app/streamlit_app.py
```

브라우저에서 `http://localhost:8501`이 열립니다 (자동으로 열리지 않으면 직접 엽니다). 끝내려면 터미널에서 `Ctrl+C`. **키 없이** 동작합니다.

메뉴: 아래쪽 탭의 홈(알림함) · 책 찾기(도서 검색) · 내 책장(즐겨찾기) · 나의 도서관(주 이용 도서관)과, 오른쪽 위 단추의 선호 설정 · 환경설정. 처음에는 책 표지 화면이 열리고, 기본 사용자는 `demo`입니다.

- **선호 설정 / 주 이용 도서관 / 환경설정**: 관심 주제·제외 조건, 주 이용 도서관(이름 검색·지도에서 근처 찾기), 알림 강도·알아서 해 줄 일, 화면 테마를 바꾸고 저장합니다. '알아서 해 줄 일'에 체크한 행동(메일 알림·카톡 알림)만 에이전트가 제안했을 때 바로 실행하고, 체크하지 않은 행동은 실행하지 않고 제안만 기록합니다. 저장한 설정은 다음 판단부터 반영됩니다.
- **알림함**: '알림'에는 바로 알린 책의 카드(표지, 대출 가능한 도서관 또는 반납일, 제목). 주 이용 도서관에서 모두 대출 중인 책에는 그 도서관 홈페이지를 여는 '예약' 버튼이 붙습니다. '이번 주 묶음'에는 급하지 않은 추천과 '확인해 볼 만한 책'(이번 주에 보류된 책과 그 이유)이 나옵니다. 침묵한 책은 화면에 나오지 않고 판단 기록(DB `decisions`, 실행 기록 `records/`)에만 남습니다. 그래서 `--no-llm`만 재생했다면 `demo`의 알림함은 비어 있습니다.
- **도서 검색**: 정보나루 도서 검색을 쓰므로 인증키가 있어야 결과가 나옵니다 (캐시 모드에서는 '조회 실패').
- **도서 정보**: 메뉴에는 없고, 도서 검색·즐겨찾기의 책 카드에서 표지나 제목을 누르면 열립니다 (주소 `/book?isbn=<ISBN13>`). 큰 표지·제목·지은이·출판사·발행 연도·ISBN, 내 책장(즐겨찾기)에 담기, 주 이용 도서관마다 대출 가능·대출 중·확인 못 함과 기준점에서의 거리를 보여 줍니다. '뒤로'를 누르면 온 화면(검색 결과 그대로)으로 돌아갑니다. 책 카드에서 열면 그 카드가 확인한 결과를 그대로 써서 정보나루를 다시 부르지 않습니다.

알림함을 키 없이 채워서 보고 싶으면 예시 판단 기록을 넣습니다. 사용자 `inbox_demo`(`demo`와 같은 설정)에 시나리오 7건을 가짜 판단(시나리오의 `expected`대로)과 가짜 소장 정보로 넣습니다. LLM·정보나루는 호출하지 않고, `demo`의 기록은 건드리지 않습니다.

```bash
uv run python scripts/seed_inbox_demo.py           # 넣기 (다시 실행하면 새로 만듦)
uv run python scripts/seed_inbox_demo.py --clear   # inbox_demo와 기록 지우기
```

브라우저에서 `http://localhost:8501/?user=inbox_demo`로 엽니다 (화면에는 사용자 ID 칸이 없고, 주소의 `?user=`가 없으면 `demo`). 근처 도서관 이름에 '(가상)'이 붙은 것은 가짜 값입니다.

## 실시간 감지기 (정보나루 인증키 필요)

재생 시나리오 대신 실제 정보나루 데이터에서 이벤트를 찾아 같은 처리 흐름(사전 필터 → 에이전트 판단)으로 보냅니다. `DATA4LIBRARY_API_KEY`와 `OPENAI_API_KEY`가 있어야 하고, `DATA4LIBRARY_MODE`는 `auto`나 `live`여야 합니다. 정보나루 데이터가 하루 1번 바뀌므로 하루 1번(아침) 실행하면 충분합니다.

```bash
uv run python -m nextbook.detectors demo
```

- 기본으로 찜한 책 대출 가능(대출 중 → 가능으로 바뀐 책)과 반납 기한만 감지합니다.
  - 찜한 책은 책마다 이벤트가 하나입니다. 여러 도서관에서 빌릴 수 있으면 `available_libraries`에 모두 담아 한 알림으로 알립니다.
- 신착은 `.env`의 `NEXTBOOK_LIVE_ARRIVALS=1`일 때만 감지합니다. 꺼져 있으면 신착 API를 부르지 않고 `신착 감지 꺼짐`을 출력합니다.
  - 처음 보는 도서관은 이번 달·지난달 신착을 '이미 본 책'(기준선)으로만 기록하고 알리지 않습니다. 다음 실행부터 새로 나타난 책만 판단합니다.
  - 최신순으로 받다가 이미 본 책이 나오면 멈춥니다. 한 달에 최대 `NEXTBOOK_ARRIVAL_MAX_PAGES`쪽(쪽당 10권, 기본 3)까지 받습니다.
  - 관심 주제·키워드에 맞지 않는 신착은 LLM에 보내지 않습니다 (관심 설정이 비어 있으면 거르지 않음).
  - LLM 판단은 하루 `NEXTBOOK_DAILY_JUDGE_LIMIT`권(기본 10)까지입니다. 넘친 책은 다음 날 먼저 판단합니다.
- 판단에 실패하면 그 책은 다음 실행에서 다시 판단하고, 종료 코드 1을 돌려줍니다.

매일 아침 자동으로 돌리려면 Windows 작업 스케줄러에 등록합니다 (PowerShell, 프로젝트 폴더에서. 신착 감지를 켜고 결과는 `logs/detectors_daily.log`에 이어 씁니다):

```powershell
$cmd = 'set NEXTBOOK_LIVE_ARRIVALS=1&& set PYTHONIOENCODING=utf-8&& .venv\Scripts\python.exe -m nextbook.detectors demo >> logs\detectors_daily.log 2>&1'
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c $cmd" -WorkingDirectory $PWD
Register-ScheduledTask -TaskName "nextbook-detectors-daily" -Action $action -Trigger (New-ScheduledTaskTrigger -Daily -At 08:00)
Unregister-ScheduledTask -TaskName "nextbook-detectors-daily" -Confirm:$false   # 지울 때
```

## 실행 기록 (records/)

대회 제출용 실행 기록 7종은 `records/`에 둡니다. 목록과 토큰 합계 표는 `records/README.md`에 있습니다. 지금 들어 있는 기록은 2026-12-21 실제 모델(gpt-6-luna)로 만든 것입니다.

| 번호 | 기록 | 의도한 판단 |
|---|---|---|
| 01 | 개입 (찜한 책) | 찜한 책 대출 가능 → 바로 알림 |
| 02 | 보류 | 관심과 일부만 겹치는 책(수학책인데 책소개에 딥러닝이 활용 사례로만 나옴) → 보류 (`data/events/demo_hold.json`) |
| 03 | 침묵 (이미 읽은 책) | 사전 필터 `already_read`, 모델 호출 없음 |
| 04 | 승인 거절 | 외부 행동 제안 → 승인 요청 → '이 행동만' 거절 → 같은 행동을 다시 요청하지 않음 |
| 05 | 설정 변경 후 재판단 | 제외 키워드 1개 추가 → 같은 신착이 알림에서 사전 필터 침묵으로 |
| 06 | 승인과 실행 | 외부 행동 제안 → 승인 요청 → 승인 → 승인한 내용 그대로 실행 (결과물 내용을 기록에 남김) |
| 07 | 중복·해결 건 침묵 | 신착 알림 뒤 같은 이벤트 재입력은 건너뜀, 다음 날 같은 책 신착은 `repeat_limit`, 반납한 책의 기한 D-1은 `already_returned` (모두 모델 호출 없음) |

04·06의 승인과 거절은 화면이 아니라 코드(`nextbook.actions`의 `approve`·`reject`)로 한 것입니다. 화면에는 승인·거절 버튼이 없고, 같은 일을 명령줄 `uv run python -m nextbook.actions list|show|approve|reject`로 할 수 있습니다.

기록마다 입력 이벤트, 설정 요약, 판단, 이유, 확인한 사실, 호출한 도구, 최종 행동, 모델, 토큰, LangSmith 실행 id, 실행 시각이 JSON과 마크다운으로 남습니다. 위치 좌표와 책표지 URL은 기록에서 뺍니다. 기록마다 임시 DB 스키마에서 실행하고 끝나면 지우므로 `demo`의 데이터는 바뀌지 않습니다.

```bash
uv run python scripts/make_run_records.py                # 실제 모델 → records/ (OPENAI_API_KEY 필요)
uv run python scripts/make_run_records.py --only 02 04   # 일부만 다시
uv run python scripts/make_run_records.py --fake         # 키 없이 가짜 모델 → logs/run_records_fake_<시각>/
```

- `--fake`는 기록 형식과 흐름을 점검하는 용도입니다. 판단은 정해 둔 답이고 `records/`에는 쓰지 않습니다.
- 의도와 다른 판단은 고치지 않고 '불일치'로 표시하며 종료 코드 1을 돌려줍니다. 보류 시나리오(`data/events/demo_hold.json`)가 없으면 02는 실행하지 않고 '불일치'로 남습니다.

설정 1개만 바꿔 같은 이벤트를 다시 판단하는 개인화 비교도 같은 방식입니다 (결과는 `logs/`에 마크다운·JSON).

```bash
uv run python scripts/compare_personalization.py          # 실제 모델 (OPENAI_API_KEY 필요)
uv run python scripts/compare_personalization.py --fake   # 키 없이 가짜 모델 (설정을 보지 않으므로 개인화 확인용은 아님)
```

## 폴더 구조

```
app/                    Streamlit 화면 (진입점 streamlit_app.py와 페이지 파일)
src/nextbook/           에이전트와 처리 흐름
  events.py replay.py     이벤트 형식, 시나리오 재생기
  detectors.py            실시간 감지기 (정보나루 인증키 필요)
  prefilter.py            사전 필터 (코드로 침묵)
  judge.py agent.py       에이전트 판단 (Deep Agents), tools.py 읽기 전용 도구
  cards.py actions.py     추천 카드·이번 주 묶음, 외부 행동(허락·승인·거절·실행)
  library_api.py          정보나루 클라이언트와 응답 캐시
  db.py *_store.py        DB 연결·마이그레이션, 프로필·이력·도서관 목록 저장소
  ui/                     화면 모듈과 테마 CSS
sql/                    마이그레이션 (001_init.sql ~ 004_library_arrival_support.sql)
data/profiles/          선호 프로필 (demo.json 예시, video.json 영상용, sample.json 검사용, 형식은 README.md)
data/events/            재생용 이벤트 시나리오 (demo_basic.json, 보류 demo_hold.json, 영상용 video_basic.json·video_again.json·video_settings.json)
data/example_cache/     재현용 정보나루 응답 (커밋함)
data/cache/             실행 중 생기는 정보나루 응답 캐시 (커밋 안 함)
scripts/                점검(check_*.py), 실행 기록·개인화 비교, 예시 데이터 스크립트
records/                제출용 실행 기록 (make_run_records.py가 만듦)
logs/                   실행 중 생기는 로그·결과물 (커밋 안 함)
docs/                   흐름도, UML
compose.yaml            재현용 PostgreSQL 18 + pgvector
.env.example            환경 변수 예시 (복사해서 .env로)
```

## 알려진 한계

- **키 없이 재현할 수 있는 범위는 예시 데이터까지입니다.** 예시 캐시에는 전국 도서관 목록, 예시 시나리오에 나오는 책(demo 7권, 영상용 UML 책 4권)의 상세·소장·대출 여부, 예시 도서관의 신착만 있습니다. 다른 책·다른 도서관을 조회하거나 도서 검색 화면을 쓰면 '조회 실패'로 나옵니다.
- **예시 시나리오(demo)는 2026-12-21 기준**입니다(영상용 시나리오는 2026-12-22~23). 예시 응답은 2026-12-16~21에 정보나루에서 받은 것입니다. 책·도서관 정보는 정보나루의 실제 응답이지만, 찜한 책 대출 가능·반납 기한·인기 순위 변화·다 읽음 이벤트는 예시 프로필에 맞춰 만든 가상 상황이고 인기 순위 숫자는 실제가 아닙니다.
- **시연 영상**의 앱 화면과 도서 검색 결과(2026-12-22 정보나루 조회), 판단 결과와 이유(gpt-6-luna)는 실제입니다. 알림을 일으킨 이벤트는 위와 같은 가상 상황이고, 판단 기록·중복·설정 비교 화면은 저장된 기록과 실행 결과를 읽기 쉽게 옮겨 그린 것입니다. 기다리는 시간은 잘라 냈습니다.
- 신착 정보를 제공하지 않는 도서관은 실제로는 정보나루가 `libCodeErr`를 돌려주지만, 키 없이 재생하면 '캐시 없음'으로 나옵니다. 둘 다 '조회 실패'로 처리됩니다. 주 이용 도서관 화면은 등록할 때 신착 첫 쪽을 한 번 받아 보고(`libCodeErr`·`libTypeErr`) 안내와 '신착 없음' 표시를 합니다. 키가 없거나 캐시 모드이면 확인하지 않아 표시가 나오지 않습니다.
- 대출 가능 여부는 정보나루 기준으로 **조회일 전날** 상태입니다.
- **모델 판단은 실행마다 달라질 수 있습니다.** 시나리오의 `expected`와 다르게 판단할 수 있고, 실행 기록에서는 이를 고치지 않고 '불일치'로 표시합니다.
- 보류 시나리오(`data/events/demo_hold.json`)의 책 『미적분의 쓸모』는 실제 응답(신대방누리도서관은 대출 가능, 구로·서울도서관은 대출 중, 2026-12-20 기준)이지만, 인기 순위 숫자는 가상입니다.
- 실행 기록의 토큰 수는 모델 답변의 `usage_metadata` 합계입니다. 서브에이전트(task 도구) 안의 호출 토큰은 들어가지 않습니다.
- 실시간 감지기는 정보나루 인증키가 있어야 합니다. 2026-12-21에 실제 정보나루·실제 모델로 `demo`에 실행해 찜한 책 대출 가능 2건을 감지했습니다(구로도서관 개입·카톡 알림 승인 요청, 같은 날 서울도서관은 중복이라 침묵). 이때 서울도서관이 알림에서 빠져, 2026-12-22에 같은 책의 도서관을 한 알림에 모두 담도록 고쳤고, 임시 DB에서 실제 정보나루·실제 모델로 다시 확인했습니다(이벤트 1건, 개입, "구로도서관 · 서울도서관에서 바로 빌릴 수 있음"). `records/`의 실행 기록 7건은 고치기 전 코드로 만든 것이고, 모두 도서관이 한 곳인 이벤트입니다. 신착은 신대방누리도서관 60권을 기준선으로 기록했고(구로·서울도서관은 정보나루가 신착 정보를 주지 않음), 같은 날부터 Windows 작업 스케줄러로 매일 08:00에 돌립니다. 그 전의 신착 감지(첫 실행 기준선, 관심 주제 필터, 하루 판단 상한)는 가짜 정보나루 응답과 가짜 판단으로만 점검했고, 실제 정보나루 응답·실제 모델·스케줄러(cron 등)로는 아직 실행하지 않았습니다. 같은 등록일 안에서 신착 순서가 날마다 바뀌면 이미 본 책에서 너무 일찍 멈출 수 있습니다. 인기 순위 변화는 실시간 감지기가 없고 재생 시나리오에서만 씁니다.
- 외부 행동(메일 알림·카톡 알림)은 결과물을 `logs/actions/`에 파일로 만들 뿐 바깥으로 보내지 않습니다. 화면에서는 이 결과물과 허락하지 않은 제안을 볼 수 없고, 명령줄(`nextbook.actions`)로 확인합니다. 에이전트가 제안하는 예약 안내문도 기록에만 남고, 화면에서는 '예약' 버튼이 대신합니다.
- '예약' 버튼은 도서관 홈페이지 첫 화면을 엽니다. 예약 방법이 도서관마다 달라 책별 예약 화면으로 바로 가지는 않습니다.
- 화면의 '현재 위치로'는 브라우저 위치를 쓰므로 PC에서는 오차가 클 수 있습니다.
- 크리스마스 테마는 12/1~12/25에만 고를 수 있습니다.

## 데이터 출처

- 도서·도서관 데이터: **도서관 정보나루** Open API (https://www.data4library.kr) — 정보공개 도서관 조회, 도서 소장여부·대출가능여부, 신착도서, 도서 소장 도서관, 도서 상세, 도서 검색
- `data/example_cache/`의 예시 응답은 2026-12-16~21에 정보나루에서 받은 것입니다. 책표지 URL(`bookImageURL`)은 화면에 표지를 그릴 때만 쓰고, 모델 입력과 실행 기록에서는 뺍니다. 인증키는 캐시에 저장하지 않습니다.
- 지도: © OpenStreetMap contributors (Leaflet)
