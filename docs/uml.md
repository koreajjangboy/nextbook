# 다음책 UML 다이어그램

시스템을 큰 단위부터 그린 UML 다이어그램입니다. 처리 흐름 전체는 [flowchart.mmd](flowchart.mmd)와 [CONCEPT.md](../CONCEPT.md) 2장을 함께 보면 됩니다.

## 1. 컴포넌트 다이어그램

`src/nextbook/` 모듈을 역할별로 묶고, 서로 무엇을 쓰는지(화살표 방향 = 호출하거나 읽고 쓰는 쪽 → 대상) 나타냈습니다.

```mermaid
flowchart TB
  user(["사용자"]) --> app["화면 (Streamlit) · 3단계 예정<br/>선호 설정 · 알림함 · 승인"]
  app -->|"설정 저장, 승인 · 거절"| FLOW

  subgraph FLOW["처리 흐름"]
    direction LR
    input["이벤트 입력<br/>detectors · replay · events"] ==> pre["사전 필터<br/>prefilter"] ==> judge["판단 에이전트<br/>judge · agent"] ==> out["카드 · 행동 제안<br/>cards · actions"]
  end

  FLOW -->|"판단 에이전트만 호출"| openai["OpenAI<br/>gpt-6-luna"]
  FLOW -.->|"판단 실행 기록"| langsmith["LangSmith<br/>판단 추적 (APAC)"]

  subgraph BASE["공통 기반"]
    direction LR
    tools["도구 6종<br/>tools"]
    store["저장소<br/>profile_store · history_store<br/>library_store · db"]
    libapi["도서관 API 연결<br/>library_api · nearby"]
  end

  FLOW -->|"읽기 · 기록 · 도구 호출 · 도서관 조회"| BASE
  store --> pg[("PostgreSQL<br/>테이블 6개")]
  libapi --> d4l["정보나루 API<br/>data4library.kr"]

  classDef ours fill:#EEEDFE,stroke:#534AB7,color:#3C3489
  classDef external fill:#E1F5EE,stroke:#0F6E56,color:#085041
  classDef person fill:#F1EFE8,stroke:#5F5E5A,color:#444441
  classDef planned fill:#F1EFE8,stroke:#5F5E5A,color:#444441,stroke-dasharray:5 4
  class input,pre,judge,out,tools,store,libapi ours
  class openai,langsmith,pg,d4l external
  class user person
  class app planned
```

보라색은 우리 코드, 청록색은 외부 서비스, 점선 테두리는 아직 만들지 않은 컴포넌트, 점선 화살표는 추적 기록입니다. 굵은 화살표가 이벤트 한 건이 지나가는 순서입니다.

### 사용 관계

그림에서는 처리 흐름에서 공통 기반으로 가는 화살표를 하나로 묶었습니다. 실제로 어느 컴포넌트가 무엇을 쓰는지는 아래와 같습니다.

| 컴포넌트 | 쓰는 대상 |
|---|---|
| 화면 | 저장소 (프로필 저장, 판단 기록·승인 요청 조회), 카드·행동 제안 (승인·거절) |
| 이벤트 입력 | 저장소 (프로필, 처리한 이벤트, 대출 가능 상태), 도서관 API 연결 (신착, 대출 가능 조회) |
| 사전 필터 | 저장소 (읽은 책, 거절 기록, 알림 횟수) |
| 판단 에이전트 | OpenAI, 도구 6종, 저장소 (판단 기록), LangSmith (실행 기록) |
| 카드·행동 제안 | 도서관 API 연결 (도서관 상태 직접 조회), 저장소 (승인 요청, 실행 결과) |
| 도구 6종 | 저장소 (프로필, 이력), 도서관 API 연결 (책 상세, 대출 가능, 신착, 근처 도서관) |

| 컴포넌트 | 모듈 | 하는 일 |
|---|---|---|
| 이벤트 입력 | `detectors`, `replay`, `events` | 실시간 감지나 시나리오 재생으로 이벤트를 만들고, 형식 검사와 중복 제거를 거쳐 다음 단계로 넘김 |
| 사전 필터 | `prefilter` | 규칙이 분명한 이벤트(읽은 책, 제외 조건, 거절한 책, 반복 한도)는 LLM 없이 침묵 |
| 판단 에이전트 | `judge`, `agent` | Deep Agents 에이전트가 도구로 사실을 확인하고 개입·보류·침묵을 정함. 알림 강도에 따라 급하지 않은 추천은 묶음으로 |
| 카드 · 행동 제안 | `cards`, `actions` | 알리는 결정이면 추천 카드를 만들고, 외부 행동은 승인 요청으로만 남김 |
| 도구 6종 | `tools` | 에이전트가 쓰는 읽기 전용 도구 (프로필, 책 상세, 대출 가능, 신착, 근처 도서관, 이력) |
| 저장소 | `profile_store`, `history_store`, `library_store`, `db` | 선호 프로필, 판단 기록, 승인 요청, 처리한 이벤트, 대출 가능 상태, 도서관 목록(월 1회 갱신) 저장 |
| 도서관 API 연결 | `library_api`, `nearby` | 정보나루 API 호출과 캐시, 기준점 근처 도서관 찾기 |

**설계 포인트**

- LLM은 판단 에이전트에서만 부릅니다. 사전 필터와 카드의 도서관 정보는 코드가 처리해서 비용을 줄이고 숫자·상태가 꾸며지지 않게 합니다.
- 에이전트의 도구는 모두 읽기 전용입니다. 외부 행동은 승인 요청으로 저장되고, 사람이 승인해야 실행됩니다.
- 판단마다 LangSmith 실행 id를 판단 기록에 남겨, 화면의 판단 근거에서 추적 기록으로 바로 이어집니다.
- 공통 설정(`config`)은 거의 모든 모듈이 쓰므로 그림에서 뺐습니다.

## 2. 클래스 다이어그램

UML 클래스 다이어그램 표기를 따릅니다. 실행 중에만 있는 객체(2-1)와 PostgreSQL 테이블(2-2)은 추상화 수준이 달라서 그림을 나눴습니다.

**표기**

- 속성은 `가시성 이름 : 자료형 [다중성] {제약}`, 연산은 `이름() : 반환형`입니다. 다중성을 적지 않으면 정확히 1개(`[1]`)입니다.
- `/`는 다른 값에서 계산되는 파생 속성(Python property)입니다.
- `«dataclass»`, `«pydantic»`, `«dict»`, `«table»`은 구현 방식을 나타내는 스테레오타입입니다. `«table»`은 UML 데이터 모델링에서 테이블을 나타낼 때 씁니다.
- 연관 끝에 이름(`judgment`, `where` 등)이 있는 경우, 같은 내용을 속성 칸에는 다시 쓰지 않습니다.
- 다른 클래스를 자료형으로 쓰는 속성은 연관선 없이 자료형 이름으로 표시합니다(예: `type : EventType`).

### 2-1. 도메인 클래스

이벤트에서 판단 결과까지 오가는 객체입니다 (`events.py`, `judge.py`, `cards.py`).

```mermaid
classDiagram
  direction LR

  class Event {
    <<dataclass>>
    +event_id : str
    +user_id : str
    +type : EventType
    +occurred_at : str
    +source : Source
    +payload : dict
    +/isbn13 : str [0..1]
    +/lib_code : str [0..1]
    +to_dict() dict
  }
  class Judgment {
    <<pydantic>>
    +decision : AgentDecision
    +urgent : bool
    +reason : str
    +evidence : str [*]
    +proposed_action : ProposedAction
  }
  class Outcome {
    <<dataclass>>
    +decision : FinalDecision
    +decision_id : int
    +run_id : str
    +action : dict [0..1]
  }
  class Card {
    <<dict>>
    +event_type : EventType
    +book : dict
    +reason : str
    +evidence : str [*]
    +status : CardStatus
    +status_text : str
    +due_date : str [0..1]
    +days_left : int [0..1]
    +checked_at : str
  }
  class LibraryStatus {
    <<dict>>
    +kind : LibraryKind
    +lib_code : str
    +lib_name : str [0..1]
    +has_book : bool [0..1]
    +loan_available : bool [0..1]
    +distance_km : float [0..1]
  }

  Outcome "1" *-- "1" Judgment : judgment
  Outcome "1" o-- "0..1" Card : card
  Card "1" *-- "*" LibraryStatus : where
  Card "1" --> "0..1" LibraryStatus : best

  class EventType {
    <<enumeration>>
    new_arrival
    wishlist_available
    due_soon
    popularity_change
    finished_reading
  }
  class Source {
    <<enumeration>>
    live
    replay
  }
  class AgentDecision {
    <<enumeration>>
    act
    hold
    silent
  }
  class FinalDecision {
    <<enumeration>>
    act
    digest
    hold
    silent
  }
  class ProposedAction {
    <<enumeration>>
    none
    reservation_guide
    email_draft
  }
  class CardStatus {
    <<enumeration>>
    available
    on_loan
    not_held
    unknown
    due_soon
    finished
  }
  class LibraryKind {
    <<enumeration>>
    main
    nearby
  }
```

| 클래스 | 코드 | 설명 |
|---|---|---|
| `Event` | `events.Event` | 감지기와 재생기가 만드는 이벤트. 종류별 필수 `payload` 키는 `EVENT_TYPES` |
| `Judgment` | `judge.Judgment` | 에이전트가 정해진 형식으로 돌려주는 판단 원본 |
| `Outcome` | `judge.Outcome` | 알림 강도를 반영한 최종 결정. `decision_id`로 판단 기록(`decisions`)을, `run_id`로 LangSmith 실행을 가리킴 |
| `Card` | `cards.build_card`가 만드는 dict | 알리는 결정(개입·묶음)일 때만 생김. `due_date`·`days_left`는 반납 기한 카드에만 있음 |
| `LibraryStatus` | 카드의 `where` 항목 dict | 도서관별 소장·대출 가능 여부. 조회에 실패하면 `has_book`·`loan_available`이 비어 있음. `best`는 `where` 중 하나 |

`Event`와 `Judgment`·`Outcome` 사이에는 서로를 가리키는 속성이 없어서 연관선을 긋지 않았습니다. 이벤트가 판단을 거쳐 결과가 되는 순서는 이 그림이 아니라 시퀀스 다이어그램으로 보여 줄 내용입니다.

### 2-2. 데이터 모델 (테이블)

`sql/001_init.sql`의 테이블입니다. `{PK}`는 기본 키, `{FK}`는 외래 키, 값 목록이 있는 `{…}`는 CHECK 제약입니다.

```mermaid
classDiagram
  direction LR

  class profiles {
    <<table>>
    +user_id : text #123;PK#125;
    +data : jsonb
    +updated_at : timestamptz
  }
  class decisions {
    <<table>>
    +id : bigserial #123;PK#125;
    +user_id : text #123;FK#125;
    +event_id : text [0..1]
    +event_type : text
    +isbn13 : text [0..1]
    +lib_code : text [0..1]
    +decision : text #123;act, hold, silent, digest#125;
    +reason : text
    +detail : jsonb
    +created_at : timestamptz
  }
  class approvals {
    <<table>>
    +id : bigserial #123;PK#125;
    +user_id : text #123;FK#125;
    +decision_id : bigint [0..1] #123;FK#125;
    +action : text
    +isbn13 : text [0..1]
    +payload : jsonb
    +status : text #123;pending, approved, rejected#125;
    +note : text [0..1]
    +requested_at : timestamptz
    +decided_at : timestamptz [0..1]
  }
  class processed_events {
    <<table>>
    +user_id : text #123;PK, FK#125;
    +event_id : text #123;PK#125;
    +processed_at : timestamptz
  }
  class availability_snapshots {
    <<table>>
    +user_id : text #123;PK, FK#125;
    +lib_code : text #123;PK#125;
    +isbn13 : text #123;PK#125;
    +has_book : boolean [0..1]
    +loan_available : boolean [0..1]
    +checked_at : timestamptz
  }
  class libraries {
    <<table>>
    +lib_code : text #123;PK#125;
    +lib_name : text
    +address : text [0..1]
    +tel : text [0..1]
    +homepage : text [0..1]
    +latitude : double precision [0..1]
    +longitude : double precision [0..1]
    +region : smallint
    +raw : jsonb
    +synced_at : timestamptz
  }

  profiles "1" -- "*" decisions
  profiles "1" -- "*" approvals
  decisions "0..1" -- "*" approvals
  profiles "1" -- "*" processed_events
  profiles "1" -- "*" availability_snapshots
```

| 테이블 | 설명 |
|---|---|
| `profiles` | 선호 설정을 jsonb 한 칸(`data`)에 통째로 저장. 안의 키는 [프로필 형식](../data/profiles/README.md) |
| `decisions` | 이벤트마다 결정과 근거. `detail`에 확인한 사실, 호출한 도구, LangSmith 실행 id, 카드 |
| `approvals` | 외부 행동 승인 요청. 실행 결과는 `payload`에 추가. 판단 기록이 지워지면 `decision_id`는 비워짐 |
| `processed_events` | 같은 이벤트를 두 번 처리하지 않게 하는 기록 |
| `availability_snapshots` | 찜한 책의 마지막 소장·대출 가능 상태. '대출 불가 → 가능' 변화 감지에 씀 |
| `libraries` | 정보공개 도서관 목록. 지역별로 받아 월 1회 자동 갱신(`library_store.py`). 사용자와 상관없는 공용 데이터라 `profiles`와 연관이 없음 (프로필의 주 이용 도서관은 jsonb 안에 `lib_code`로만 둠) |

- `libraries`를 뺀 모든 테이블은 사용자(`profiles`)에 묶이고, 사용자를 지우면 함께 지워집니다.
- `decisions`와 `approvals`의 다중성은 스키마 기준입니다. 스키마는 판단 하나에 승인 요청 여러 건을 허용하지만, 지금 코드는 판단 하나에 최대 한 건만 만듭니다.
- Mermaid는 클래스 본문 안의 `{ }`를 문법으로 읽기 때문에, 원본에는 `#123;PK#125;`로 적었습니다. 그림에는 `{PK}`로 보입니다.

## 3. 시퀀스 다이어그램

이벤트 한 건이 들어와 판단을 거쳐 승인까지 가는 순서입니다. 실시간 감지기(`detectors`)와 재생기(`replay`)는 같은 `replay.process`를 거치므로 두 경로 모두 이 순서를 따릅니다. 메시지 이름은 실제 함수 이름입니다 (`replay.py`, `prefilter.py`, `judge.py`, `cards.py`, `actions.py`).

```mermaid
sequenceDiagram
  autonumber
  actor U as 사용자
  participant R as 이벤트 입력<br/>replay.process
  participant F as 사전 필터<br/>prefilter
  participant J as 판단<br/>judge
  participant A as 에이전트<br/>Deep Agents
  participant L as OpenAI<br/>gpt-6-luna
  participant T as 도구 6종<br/>tools
  participant C as 카드<br/>cards
  participant X as 행동 제안<br/>actions
  participant H as 저장소<br/>PostgreSQL
  participant D as 정보나루 API

  R->>R: validate(event) 형식 검사
  R->>H: is_event_processed()
  alt 이미 처리한 이벤트
    H-->>R: true → 건너뜀
  else 처음 보는 이벤트
    R->>F: handler(event)
    F->>H: load_profile()
    F->>F: apply() 규칙 검사
    alt 규칙에 걸림 (읽은 책, 제외 조건, 거절한 책, 반복 한도)
      F->>H: record_decision(silent, stage=prefilter)
    else 통과
      F->>J: next_handler(event)
      J->>A: invoke(이벤트 메시지, run_id)
      Note over A: LangSmith에 judge:{type} 실행으로 기록
      loop 사실 확인 (보통 3~4회)
        A->>L: 메시지와 도구 목록
        L-->>A: 도구 호출 요청
        A->>T: 도구 실행
        alt 프로필·이력 도구
          T->>H: 프로필, 판단 이력 조회
        else 도서관 도구
          T->>D: 책 상세, 대출 가능, 신착, 근처 도서관 조회
        end
        T-->>A: 조회 결과 (JSON)
      end
      A->>L: 확인한 사실로 판단 요청
      L-->>A: Judgment (act / hold / silent)
      A-->>J: structured_response
      J->>H: load_profile() 알림 강도
      J->>J: final_decision() → act / digest / hold / silent
      opt 알리는 결정 (개입·묶음)
        J->>C: build_card()
        C->>D: 도서관별 소장·대출 가능 조회
        C-->>J: card
      end
      J->>H: record_decision(근거, 호출한 도구, run_id, card)
      opt card가 있고 proposed_action ≠ none
        J->>X: propose()
        X->>H: request_approval(pending, 미리보기)
        opt 승인이 필요 없는 행동으로 설정됨
          X->>X: execute() 자동 실행
        end
      end
      J-->>F: Outcome
    end
    R->>H: mark_event_processed()
  end

  Note over U,X: 나중에 사용자가 승인 대기 목록을 확인 (알림함 화면 또는 CLI)
  U->>X: approve(id) 또는 reject(id, scope)
  alt 승인
    X->>H: decide_approval(approved)
    X->>X: execute() 미리보기를 파일로 저장, 발송은 하지 않음
    X->>H: record_action_result()
  else 거절
    X->>H: decide_approval(rejected, reject_scope)
    Note over F,H: 이 행동만(action): 같은 책에 같은 행동을 다시 제안하지 않음<br/>이 책 관심 없음(book): 이후 사전 필터에서 침묵
  end
```

실선 화살표는 호출, 점선 화살표는 응답입니다. `alt`는 둘 중 하나, `opt`는 조건이 맞을 때만, `loop`는 반복입니다.

- **사전 필터에서 끝나는 경로 (4~7번):** 규칙이 분명한 이벤트는 LLM을 부르지 않고 침묵으로 기록합니다.
- **에이전트의 사실 확인 (loop):** 에이전트가 OpenAI에 메시지와 도구 목록을 보내면, 모델이 필요한 도구를 고르고 에이전트가 실행합니다. 이를 반복한 뒤 정해진 형식(`Judgment`)으로 답합니다. 실행 전체가 LangSmith에 `judge:{type}` 이름과 `run_id`로 기록됩니다.
- **카드:** 도서관 상태는 LLM이 아니라 코드가 정보나루 API로 직접 조회합니다. 주 이용 도서관을 우선순위대로 조회하다가 빌릴 수 있는 곳을 찾으면 멈추고, 없으면 근처 도서관을 찾습니다.
- **승인:** 외부 행동은 승인 요청(`pending`)으로만 저장됩니다. 승인하면 미리보기를 `logs/actions/`에 파일로 저장할 뿐 발송하지 않습니다. 거절은 범위가 두 가지입니다. '이 행동만 거절'이면 같은 책에 같은 행동을 다시 제안하지 않고(승인 요청을 만들지 않음) 책 알림은 계속하며, '이 책 관심 없음'이면 그 책은 이후 사전 필터에서 침묵합니다. 범위는 `approvals.payload.reject_scope`에 남깁니다.
- **처리 완료 표시:** 처리가 예외 없이 끝나야 `mark_event_processed()`를 기록합니다. 중간에 실패한 이벤트는 다음 실행 때 다시 처리됩니다.
- 그림에서 뺀 것: 정보나루 API 캐시, 형식이 잘못된 이벤트를 따로 모으는 처리.
