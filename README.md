# lotto-results

"토요일 로또" 앱이 쓰는 **로또 6/45 당첨번호 공개 데이터**입니다.

GitHub Actions가 매주 추첨 뒤에 동행복권 공개 당첨결과를 받아 검증하고, `docs/lotto_v1.json` 하나로 만들어 GitHub Pages로 배포합니다. 앱은 빌드에 같이 넣은 기록(seed)을 먼저 쓰고, 이 파일에서 새 회차만 받습니다. 이 파일이 늦거나 없어도 앱은 seed와 동행복권 직접 조회로 돌아갑니다.

- 배포 주소: `https://jinhom6225.github.io/lotto-results/lotto_v1.json`
- 크기: 약 137KB (1,253회 기준, gzip 전송 약 53KB). 한 주에 한 줄(약 110바이트)씩 늘어납니다.
- 호출량: 한 번 실행에 동행복권 1~2건 + 미러 1~2건, 주 3번. 사용자 수와 무관합니다.

## 데이터 출처

| 순서 | 출처 | 주소 | 쓰는 때 |
|---|---|---|---|
| 1 | 동행복권 당첨결과 페이지의 JSON | `https://www.dhlottery.co.kr/lt645/selectPstLt645Info.do?srchLtEpsd=all` (브라우저 User-Agent + Referer `https://www.dhlottery.co.kr/lt645/result`) | 항상 먼저 |
| 2 | smok95 공개 미러 (GitHub Pages) | `https://smok95.github.io/lotto/results/all.json` · `latest.json` · `{회차}.json` | 1이 실패하면 전체 기록(`all.json`), 1이 성공하면 대조용(`latest.json`) |

- 당첨번호 출처 표기: **동행복권 공개 당첨결과** (참고용, 실제 당첨 여부는 동행복권·판매점에서 확인). 동행복권 로고는 쓰지 않습니다.
- 이 저장소와 파일에는 **API 키도, 개인정보도 없습니다.** 텔레그램 토큰은 저장소 Secret으로만 Actions에 전달됩니다.

## 파일 구조 (schema 1)

한 줄에 회차 하나씩 쓴 compact JSON입니다(전체가 하나의 올바른 JSON).

```json
{"schema":1,"updated_at":"2026-12-09T04:08:47+09:00","latest_round":1253,"latest_date":"2026-12-05","source":"dhlottery","fields":["round","date","numbers","bonus","winners","amounts"],"draws":[
[1,"2002-12-07",[10,23,29,33,37,40],16,[0,1,28,2537,40155],[0,143934100,5140500,113400,10000]],
…
[1253,"2026-12-05",[6,12,16,20,32,41],18,[16,89,3799,167446,2664568],[1681434985,50380075,1180265,50000,5000]]
]}
```

| 키 | 뜻 |
|---|---|
| `schema` | 형식 번호. 키 이름·배열 순서가 바뀌면 올리고 파일 이름도 `lotto_v2.json`으로 바꿉니다. |
| `updated_at` | **내용(`draws`)이 마지막으로 바뀐 시각** (KST, ISO 8601). 실행할 때마다 바뀌지 않습니다. 정상이면 매주 토요일 밤에 한 번 바뀝니다. |
| `latest_round` / `latest_date` | 마지막 회차 번호와 추첨일 (`YYYY-MM-DD`, 토요일). |
| `source` | 마지막으로 파일을 쓸 때 쓴 출처: `dhlottery` 또는 `smok95`. |
| `fields` | `draws` 한 줄의 배열 순서 (아래). |
| `draws` | 1회부터 마지막 회차까지 회차 순서대로, 빠짐없이. |

`draws`의 한 줄 = `[round, date, numbers, bonus, winners, amounts]`

| 위치 | 이름 | 형식 |
|---|---|---|
| 0 | `round` | 회차 (정수, 1부터) |
| 1 | `date` | 추첨일 `"YYYY-MM-DD"` |
| 2 | `numbers` | 당첨번호 6개, 오름차순 |
| 3 | `bonus` | 보너스 번호 |
| 4 | `winners` | 1~5등 당첨자 수 `[1등, 2등, 3등, 4등, 5등]` |
| 5 | `amounts` | 1~5등 **1인당** 당첨금(원) `[1등, …, 5등]`. 당첨자가 없는 등수는 0 |

앱은 `fields`를 확인하고 위치로 읽으면 됩니다. 새로 받은 파일의 `latest_round`가 앱이 가진 마지막 회차보다 크면 그 뒤 줄만 쓰면 됩니다.

## 검증 규칙

하나라도 어기면 그 출처는 실패입니다.

1. 회차마다 번호 6개, 모두 1~45, 서로 다름. 보너스도 1~45이고 당첨번호 6개에 없음.
2. 등수 5개, 당첨자 수·당첨금은 0 이상 (갓 나온 회차의 당첨금 0은 허용 — 다음 실행에서 채워지면 다시 씀).
3. 회차가 1부터 빠짐없이 이어짐.
4. 추첨일이 회차 순서대로 늘어남.
5. 마지막 회차 추첨일이 토요일이고, 오늘(KST)보다 뒤가 아님.

추가로:

- **두 출처 대조**: 동행복권이 성공하면 미러의 `latest.json`과 회차·날짜·번호·보너스를 비교합니다. 미러가 한 회차 늦으면(토요일 밤에 흔함) 미러의 마지막 회차를 동행복권의 같은 회차와 비교하고, 미러가 앞서면 미러의 `{동행복권 마지막 회차}.json`과 비교합니다. **같은 회차가 다르면 실패**입니다. 미러가 응답하지 않으면 대조 없이 동행복권 값을 씁니다(요약에 표시). 당첨금은 대조하지 않습니다.
- **회차 후퇴 금지**: 새 데이터의 마지막 회차가 이전 파일보다 작으면 실패입니다.

## 실패하면

- 동행복권이 실패(접속 오류, JSON이 아닌 응답·차단 페이지, 필드 없음, 검증 실패)하면 미러 `all.json`을 받아 같은 규칙으로 검증해 씁니다(`source: smok95`).
- 둘 다 실패하거나, 대조가 어긋나거나, 회차가 후퇴하면 **이전 `docs/lotto_v1.json`을 건드리지 않고** 종료 코드 1로 끝납니다 → 워크플로가 실패로 끝나고 텔레그램 실패 알림이 갑니다.
- 각 요청은 실패 시 5초 뒤 한 번 더 시도합니다.
- 내용이 같으면 파일을 다시 쓰지 않습니다 → 커밋이 없고 Pages ETag도 그대로라 앱은 304만 받습니다.

## 실행 시각

| KST | UTC (cron) | 이유 |
|---|---|---|
| 토 21:10 | 토 12:10 (`10 12,13 * * 6`) | 추첨(약 20:35) 뒤 첫 확인 |
| 토 22:10 | 토 13:10 | 21:10에 아직 없거나 당첨금이 비었을 때 |
| 일 09:10 | 일 00:10 (`10 0 * * 0`) | 마지막 확인 |

GitHub 예약 실행은 몇 분~수십 분 늦을 수 있습니다. 수동 실행(Run workflow)도 됩니다.

## 알림 (텔레그램)

- **매 실행마다** 결과를 보냅니다(주 3번 + 수동). 성공: `1253회 2026-12-05 [6 12 16 20 32 41 + 18] | source=dhlottery | crosscheck=match (round 1253) | changed=true` 형식의 요약 + 파일 변경 여부. 예정 회차보다 늦으면 `behind schedule (expected N)`이 붙습니다(실패는 아님).
- 실패: 실패 상태와 Actions 실행 링크.
- 수동 실행에서 `force_fail`을 켜면 일부러 실패해 실패 알림을 점검할 수 있습니다.
- keepalive job이 매 실행마다 워크플로를 다시 켜서, 공개 저장소 예약 실행이 60일 무활동으로 멈추지 않게 합니다.

## 필요한 Secret (이름만)

| 이름 | 내용 |
|---|---|
| `TELEGRAM_BOT_TOKEN` | 텔레그램 봇 토큰 (lh-notice-cache와 같은 봇을 쓰면 같은 값) |
| `TELEGRAM_CHAT_ID` | 알림 받을 채팅 ID (lh-notice-cache와 같은 채팅이면 같은 값) |

둘 중 하나라도 없으면 알림만 꺼지고(경고) 데이터 갱신은 그대로 합니다.

## 처음 설정 (진호님)

1. **공개 저장소 만들기:** GitHub에서 `jinhom6225/lotto-results`를 **Public**으로, README 없이 빈 저장소로 만듭니다.
2. **push:**
   ```bash
   git -C ~/Documents/jinhom6225/lotto-results remote add origin git@github-jinhom:jinhom6225/lotto-results.git
   git -C ~/Documents/jinhom6225/lotto-results push -u origin main
   ```
3. **Secret 등록:** Settings → Secrets and variables → Actions → New repository secret → `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
4. **Pages 켜기:** Settings → Pages → Build and deployment → Source: **Deploy from a branch** → Branch: **main**, 폴더 **/docs** → Save.
5. **첫 수동 실행:** Actions → "Build lotto results" → Run workflow. 텔레그램 요약의 `source=`를 확인합니다.
   - `source=dhlottery` → Actions 러너(해외 IP)에서 동행복권이 열림. 정상.
   - `source=smok95` + `primary failed (...)` → 러너에서 동행복권이 막힘. 미러로는 돌아가지만, research §5-3 순서로 대응을 정합니다(계획 변경이면 A항목).
6. (선택) `force_fail`을 켜고 한 번 더 실행해 실패 알림이 오는지 확인합니다.

## 로컬 실행·테스트

```bash
python3 -m unittest discover -s tests -v      # 네트워크 없이 단위 테스트 (CI와 같음)
python3 -m pytest tests                        # pytest가 있으면 같은 테스트를 pytest로
python3 scripts/fetch.py --output docs/lotto_v1.json
```

Python 3.12 이상, 표준 라이브러리만 씁니다. 테스트 fixture(`tests/fixtures/`)는 2026-12-08에 저장한 실제 응답입니다(동행복권 전체 JSON, smok95 `all.json`·`latest.json`).
# lotto-results
