# 실행 기록

`scripts/make_run_records.py`가 자동으로 만든 파일입니다. 직접 고치지 마세요.

- 만든 시각: 2026-12-21T09:37:40+09:00
- 기록 7건, 모드: real
- 기록마다 새 임시 DB 스키마에서 실행하고 끝난 뒤 지움. 위치 좌표와 책표지 URL은 기록에서 뺌
- 토큰은 판단 기록의 `tokens`(모델 답변의 usage_metadata 합)입니다. 사전 필터에서 끝난 판단은 모델을 부르지 않아 '없음'

## 기록 목록

| 번호 | 기록 | 결과 | 판단 | 모델 | 실행 시각 | 파일 |
|---|---|---|---|---|---|---|
| 01 | 개입 (추천) | 일치 | 개입 (에이전트 act, 강도 normal) | openai:gpt-6-luna | 2026-12-21T09:36:44+09:00 | [01_intervene.md](01_intervene.md) |
| 02 | 보류 | 일치 | 보류 (에이전트 hold, 강도 normal) | openai:gpt-6-luna | 2026-12-21T09:36:52+09:00 | [02_hold.md](02_hold.md) |
| 03 | 침묵 (이미 읽은 책) | 일치 | 침묵 (사전 필터 already_read) | 호출 없음 | 2026-12-21T09:37:02+09:00 | [03_silent_already_read.md](03_silent_already_read.md) |
| 04 | 승인 거절과 같은 행동 재제안 차단 | 일치 | 개입 (에이전트 act, 강도 normal) → 침묵 (에이전트 silent, 강도 normal) | openai:gpt-6-luna | 2026-12-21T09:37:03+09:00 | [04_approval_rejected.md](04_approval_rejected.md) |
| 05 | 설정 변경 후 재판단 | 일치 | 묶음 (에이전트 act, 강도 normal) → 침묵 (사전 필터 excluded) | openai:gpt-6-luna | 2026-12-21T09:37:16+09:00 | [05_settings_rejudge.md](05_settings_rejudge.md) |
| 06 | 승인과 실행 | 일치 | 개입 (에이전트 act, 강도 normal) | openai:gpt-6-luna | 2026-12-21T09:37:25+09:00 | [06_approval_executed.md](06_approval_executed.md) |
| 07 | 중복·해결 건 침묵 | 일치 | 묶음 (에이전트 act, 강도 normal) → 침묵 (사전 필터 repeat_limit) → 침묵 (사전 필터 already_returned) | openai:gpt-6-luna | 2026-12-21T09:37:31+09:00 | [07_duplicate_resolved.md](07_duplicate_resolved.md) |

## 토큰 합계

| 번호 | 기록 | 모델 판단 횟수 | 입력 | 출력 | 합계 |
|---|---|---|---|---|---|
| 01 | 개입 (추천) | 1 | 9,001 | 381 | 9,382 |
| 02 | 보류 | 1 | 14,066 | 559 | 14,625 |
| 03 | 침묵 (이미 읽은 책) | 0 | 없음 | 없음 | 없음 |
| 04 | 승인 거절과 같은 행동 재제안 차단 | 2 | 22,980 | 675 | 23,655 |
| 05 | 설정 변경 후 재판단 | 1 | 14,696 | 530 | 15,226 |
| 06 | 승인과 실행 | 1 | 8,966 | 498 | 9,464 |
| 07 | 중복·해결 건 침묵 | 1 | 14,256 | 494 | 14,750 |
| | **전체** | 7 | 83,965 | 3,137 | 87,102 |
