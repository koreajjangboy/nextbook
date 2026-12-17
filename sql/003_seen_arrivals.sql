-- 신착 실시간 감지에서 '본 책' (Step 4-3 사전 조건). 사용자·도서관·ISBN마다 한 줄.
-- 여러 번 실행해도 안전하도록 IF NOT EXISTS를 쓴다.
--   baseline : 처음 보는 도서관의 기존 신착. 기준선으로만 기록하고 알리지 않음
--   pending  : 새로 본 신착. 아직 처리하지 않음 (하루 판단 상한을 넘으면 다음 날로 이월)
--   filtered : 관심 KDC·세부 KDC·키워드에 맞지 않아 LLM에 보내지 않음
--   done     : 처리 흐름(사전 필터 → 판단)을 마침
-- '이미 본 책에서 멈추기'는 이 표에 줄이 있는지(상태와 상관없이)로 판단한다.
CREATE TABLE IF NOT EXISTS seen_arrivals (
    user_id     text NOT NULL REFERENCES profiles (user_id) ON DELETE CASCADE,
    lib_code    text NOT NULL,
    isbn13      text NOT NULL,
    lib_name    text,
    month       text NOT NULL,                -- 받은 신착 목록의 달 (yyyy-mm)
    reg_date    text,                         -- 도서관 등록일 (정보나루 응답 그대로)
    book        jsonb NOT NULL DEFAULT '{}'::jsonb,  -- 이벤트에 넣을 책 정보 (표지 URL 없음)
    status      text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('baseline', 'pending', 'filtered', 'done')),
    queued_on   date NOT NULL,                -- 대기에 들어간 날 (KST). 오래된 대기부터 처리
    judged_on   date,                         -- 처리를 마친 날 (KST)
    llm_judged  boolean NOT NULL DEFAULT false,  -- LLM 판단까지 갔는지 (하루 상한에 셈)
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, lib_code, isbn13)
);
CREATE INDEX IF NOT EXISTS seen_arrivals_queue_idx ON seen_arrivals (user_id, status, queued_on);
CREATE INDEX IF NOT EXISTS seen_arrivals_judged_idx ON seen_arrivals (user_id, judged_on) WHERE llm_judged;
