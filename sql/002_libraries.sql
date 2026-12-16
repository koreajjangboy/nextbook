-- 정보공개 도서관 목록. 정보나루 libSrch로 전국 목록을 받아 월 1회 갱신한다 (library_store.py).
-- 도서관 이름 검색, 근처 도서관 찾기, 도서관 → 지역 매핑을 API 호출 없이 처리하려고 둔다.
CREATE TABLE IF NOT EXISTS libraries (
    lib_code    text PRIMARY KEY,
    lib_name    text NOT NULL,
    address     text,
    tel         text,
    homepage    text,
    latitude    double precision,
    longitude   double precision,
    region      smallint,            -- 광역 지역 코드 (11 서울 ~ 39 제주). 주소로 정하고, 모르면 비움
    raw         jsonb NOT NULL DEFAULT '{}'::jsonb,  -- 정보나루 응답 원본
    synced_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS libraries_region_idx ON libraries (region);
ALTER TABLE libraries ALTER COLUMN region DROP NOT NULL;  -- 12/16 처음 만든 테이블 보정
