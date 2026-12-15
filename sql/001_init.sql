-- 다음책 (NextBook) 초기 스키마. 로컬과 EC2에서 똑같이 실행한다.
-- 여러 번 실행해도 안전하도록 IF NOT EXISTS를 쓴다.

-- pgvector: 확장만 켜 둔다. 임베딩 테이블은 필요해지면 다음 마이그레이션에서 만든다.
CREATE EXTENSION IF NOT EXISTS vector;

-- 선호 프로필. 화면에서 설정을 통째로 저장하므로 jsonb 한 칸에 둔다.
-- 형식은 data/profiles/README.md 참고.
CREATE TABLE IF NOT EXISTS profiles (
    user_id     text PRIMARY KEY,
    data        jsonb NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- 판단 기록: 이벤트마다 개입(act) / 보류(hold) / 침묵(silent) / 묶음(digest) 중 하나와 근거.
CREATE TABLE IF NOT EXISTS decisions (
    id          bigserial PRIMARY KEY,
    user_id     text NOT NULL REFERENCES profiles (user_id) ON DELETE CASCADE,
    event_id    text,
    event_type  text NOT NULL,
    isbn13      text,
    lib_code    text,
    decision    text NOT NULL CHECK (decision IN ('act', 'hold', 'silent', 'digest')),
    reason      text NOT NULL,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS decisions_user_isbn_idx ON decisions (user_id, isbn13);
CREATE INDEX IF NOT EXISTS decisions_user_time_idx ON decisions (user_id, created_at DESC);

-- 외부 행동 승인 요청 (예약 안내, 메일 초안 등).
CREATE TABLE IF NOT EXISTS approvals (
    id           bigserial PRIMARY KEY,
    user_id      text NOT NULL REFERENCES profiles (user_id) ON DELETE CASCADE,
    decision_id  bigint REFERENCES decisions (id) ON DELETE SET NULL,
    action       text NOT NULL,
    isbn13       text,
    payload      jsonb NOT NULL DEFAULT '{}'::jsonb,
    status       text NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'approved', 'rejected')),
    note         text,
    requested_at timestamptz NOT NULL DEFAULT now(),
    decided_at   timestamptz
);
CREATE INDEX IF NOT EXISTS approvals_user_status_idx ON approvals (user_id, status);

-- 처리한 이벤트. 같은 이벤트를 다시 넣어도 두 번 처리하지 않게 한다.
CREATE TABLE IF NOT EXISTS processed_events (
    user_id      text NOT NULL REFERENCES profiles (user_id) ON DELETE CASCADE,
    event_id     text NOT NULL,
    processed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, event_id)
);

-- 찜한 책의 마지막 소장·대출 가능 상태. '대출 불가 → 가능' 변화를 감지하는 데 쓴다.
CREATE TABLE IF NOT EXISTS availability_snapshots (
    user_id         text NOT NULL REFERENCES profiles (user_id) ON DELETE CASCADE,
    lib_code        text NOT NULL,
    isbn13          text NOT NULL,
    has_book        boolean,
    loan_available  boolean,
    checked_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, lib_code, isbn13)
);
