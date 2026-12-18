# 선호 프로필 형식

- `sample.json`: 검사 스크립트가 쓰는 빈 프로필 (도서관·읽은 책 없음)
- `demo.json`: 예시 프로필. 주 이용 도서관은 서울특별시교육청구로도서관·서울도서관·신대방누리도서관, 기준점은 구로디지털단지역. 읽은 책·찜한 책·대출 중인 책이 하나씩 있음. 예시 시나리오 `data/events/demo_basic.json`과 짝

코드 값은 도서관 정보나루 API 매뉴얼(v20260620)의 '20. 코드'를 따릅니다. 그래서 API 파라미터와 응답 필드(`class_no`, `addition_symbol` 등)와 바로 비교할 수 있습니다.

| 필드 | 설명 | 값 |
|---|---|---|
| `reader.age` | 연령 코드. 인기대출 조회의 `age`에 씀 | `0` `6` `8` `14` `20` `30` `40` `50` `60` `-1` |
| `reader.gender` | 성별 코드 (선택) | `0` 남성, `1` 여성, `2` 미상, `null` 미입력 |
| `libraries` | 주 이용 도서관 (저장소는 개수 제한 없음, 선호 설정 화면에서는 최대 20곳). 사용자가 전체 도서관에서 이름으로 검색해 등록 | `{"lib_code", "lib_name", "address", "priority"}` |
| `home_point` | 근처 도서관 찾기의 기준점. 화면 지도에서 클릭해 정함 (선택) | `{"lat", "lon", "label"}` 또는 `null` |
| `nearby_radius_km` | 근처 도서관 찾기 반경 | `1` ~ `10` (기본 `3`) |
| `interests.kdc` | 선호 대주제 | `0` 총류 ~ `9` 역사 |
| `interests.keywords` | 선호 키워드 | 문자열 |
| `exclude.add_code` | 제외할 독자 대상 (ISBN 부가기호 첫 자리). 선호 설정 화면에서는 뺐고, 저장된 값은 그대로 두며 사전 필터에는 계속 쓰임 | 예: `5` 학습참고서1(중고), `6` 학습참고서2(초등) |
| `exclude.dtl_kdc` | 제외할 주제. 분류번호가 이 코드로 시작하면 제외. 화면에서는 대주제(한 자리)에서 고름, 예전에 저장한 두 자리 값도 그대로 동작 | 예: `8` 문학, `81` |
| `exclude.keywords` | 제외 키워드. 제목·소개·분류명에 글자 그대로 들어 있으면 제외 | 문자열 |
| `alert_level` | 알림 강도 | `quiet` 조용 / `normal` 보통 / `active` 적극 |
| `approval_required` | 실행 전 승인이 필요한 외부 행동 | `reservation_guide` 예약 안내, `email_draft` 메일 초안, `kakao_message` 카톡 알림 (목록에 없는 행동은 승인 없이 실행) |
| `ui_theme` | 화면 겉모습 '내 책 고르기' (선택, 없으면 신규 사용자로 보고 `passport`. 초기 데이터 파일로 처음 만드는 프로필도 없으면 `passport`). 이벤트 테마는 기간(KST)에만 화면에서 고를 수 있고, 기간이 끝나면 `ui_theme_before_event`의 책으로 보임(없으면 `manuscript`). 판단에는 쓰지 않음 | `manuscript` 중세 필사본 / `seonjang` 한국 옛 책(선장본) / `passport` 독서 여권 / `giftwrap` 선물 포장 책(12/1~12/25) |
| `ui_theme_before_event` | 이벤트 테마를 고르기 전에 쓰던 책. 환경설정에서 이벤트 테마를 저장할 때 함께 저장되고, 기간 중 다른 책을 고르거나 기간 뒤 환경설정을 저장하면 지워짐 (선택, `ui_theme`이 이벤트 테마일 때만) | 기간 없는 테마 id |
| `ui_theme_event_until` | 고른 이벤트 테마의 이번 기간 끝 날짜(KST). 이 날이 지나면 이듬해 같은 기간이 와도 저절로 이벤트 테마로 돌아가지 않음 (선택, `ui_theme`이 이벤트 테마일 때만) | `YYYY-MM-DD` |
| `read_books` | 읽은 책 (중복 추천 방지) | `{"isbn13", "title", "finished_on"}` |
| `wishlist` | 찜한 책 (대출 가능 알림) | `{"isbn13", "title", "added_on"}` |
| `loans` | 대출 중인 책 (반납 기한 알림) | `{"isbn13", "title", "lib_code", "due_date"}` |

알림 이력과 거절 이력은 실행 중에 쌓이는 데이터라서 프로필이 아니라 별도 저장소에 둡니다.
