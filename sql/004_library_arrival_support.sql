-- 도서관이 정보나루에 신착 정보를 주는지 (U-2). 주 이용 도서관을 등록할 때 한 번 확인해 두고 다시 부르지 않는다.
-- libraries 표와 따로 둔다: 도서관 목록 갱신(sync)·복사(copy_from)가 libraries를 지우고 다시 넣어도 확인 결과가 남게.
-- 확인한 결과만 넣는다 (캐시 모드·키 없음·조회 실패는 '확인 못 함'이라 넣지 않고, 다음 등록 때 다시 확인).
-- 여러 번 실행해도 안전하도록 IF NOT EXISTS를 쓴다.
CREATE TABLE IF NOT EXISTS library_arrival_support (
    lib_code    text PRIMARY KEY,
    provides    boolean NOT NULL,     -- true: 신착 응답을 받음, false: libCodeErr·libTypeErr (신착 정보 없음)
    basis       text,                 -- 근거: 'response'(이번 호출), 'cache'(저장된 응답), 또는 오류 코드
    checked_at  timestamptz NOT NULL DEFAULT now()
);
