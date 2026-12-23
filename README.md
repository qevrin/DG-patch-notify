# DG-patch-notify

한국시간 **20:00 수집 및 Gemini 요약, 21:00 Discord 발송** 서비스입니다. GitHub Actions는 수집·검증·Cloudflare 업로드만 하고 Discord 웹훅을 사용하지 않습니다. Worker만 실제 발송합니다.

| 대상 | 수집 | 발송 |
|---|---|---|
| 오버워치 패치노트 | 매일 20:00 | 매일 21:00, 신규만 |
| 배틀그라운드 PC 쿠폰 (Steam/카카오) | 매일 20:00 | 매일 21:00, 검증된 신규만 |
| 발로란트·PUBG 패치노트 | 격주 수요일 20:00 | 같은 날 21:00 |

격주 기준: 2026-12-16 (이후 12-30, 01-13 등). 한국 시간대 고정.
GitHub 자체 cron은 지연될 수 있습니다. Worker의 20:00 dispatch가 있으면 수집 작업을 별도로 요청합니다. 실제 실행이 시간 창을 넘기면 해당 슬롯은 발송하지 않습니다. 다음 날로 임의 이동하지 않습니다. 503은 실패한 준비 작업만 10분 후 다시 시도하며, 슬롯 종료 시 중단합니다.

## 배포
- Cloudflare D1: `migrations/002_coupon_slot.sql`을 기존 DB에 한 번 적용하고, `worker.mjs`를 배포합니다. 이전 기록은 유지합니다.
- Cloudflare Cron: `0 11 * * *` (수집 요청), `0 12 * * *` (발송), UTC.
- Worker bindings: DB, UPLOAD_TOKEN, SEND_TOKEN, 네 Discord webhook secrets, 기존 쿠폰 채널/서버 변수. 선택적 GITHUB_DISPATCH_TOKEN은 이 저장소의 Actions write만 허용합니다.
- GitHub: WORKER_BASE_URL 변수, GEMINI_API_KEY / WORKER_UPLOAD_TOKEN / CF_ACCESS_CLIENT_ID / CF_ACCESS_CLIENT_SECRET secrets.
- 기존 직접 발송 workflow가 종료 후 Worker `SCHEDULED_DELIVERY_ENABLED=true`, `COUPON_DELIVERY_ENABLED=true`, `MANUAL_SEND_ENABLED=false`.
- Actions의 Check Cloudflare Connection으로 인증 및 잘못된 요청 거부를 검증합니다. 기존 수동 upload-worker workflow는 시험용이며 운영 실행은 Production prepare and upload only를 사용합니다.

기존 GitHub seen 기록과 D1의 URL/code 중복 제한을 모두 확인합니다. 독립된 게임 작업 간 오류는 다른 게임을 막지 않습니다. Worker는 원래 슬롯의 현재 작업만 읽고 배너·카드 수신 ID를 기록합니다. 응답 유실 등 발송 여부가 불확실할 때 자동 중복 발송하지 않습니다.

쿠폰은 공식 공지와 CouponQuest를 함께 확인합니다. 공식 코드·PC 플랫폼·만료 근거가 불명확하거나 모바일/콘솔 전용이면 업로드하지 않습니다.

## 테스트
```sh
python -m unittest discover -s scripts -p 'test_*.py'
node scripts/test_worker_slot.mjs
```
정기 실제 발송은 Cloudflare Cron Events, D1 상태 및 Discord 메시지 ID로 확인합니다. 테스트 신호만으로 정상 운영을 확정하지 않습니다.
