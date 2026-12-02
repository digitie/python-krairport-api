---
name: krairport-python-builder
description: 한국공항공사(KAC)와 인천국제공항공사(IIAC) 공개 API를 함께 다루는 `krairport` Python client를 구현, 확장, 디버깅, 문서화할 때 사용한다.
---

# Krairport Python Library Builder

`krairport`는 KAC와 IIAC 공항 공개 API를 하나의 Python client로 묶는 라이브러리다. 공개 동작을 바꾸기 전에는 `README.md`와 `krairport-api.md`를 먼저 읽는다.

## 문서 언어 정책

이 저장소의 모든 Markdown/RST 문서는 한글로 작성한다. provider field, code identifier, 명령어, URL, protocol literal처럼 보존해야 하는 값만 원문을 유지한다.

## 프로젝트 불변 조건

1. Provider 경계는 실제로 다르다. `ICN`은 IIAC, 그 외 국내 공항은 KAC가 기본이다.
2. 사용자에게는 `KrairportClient` 하나를 제공하되 KAC/IIAC HTTP와 parsing은 분리한다.
3. KAC는 XML endpoint가 많으므로 JSON을 가정하지 않는다.
4. IIAC는 대체로 `type=json`을 지원하지만 XML fallback을 유지한다.
5. data.go.kr service key는 `DATA_GO_KR_SERVICE_KEY`만 사용한다.
6. 모든 schedule timestamp는 KST로 해석한다. Windows 의존성에는 `tzdata`를 유지하고 `_time.py`의 UTC+9 fallback을 보존한다.
7. Provider mismatch를 조용히 넘기지 않는다. KAC 전용 endpoint에 `ICN`을 요청하면 `UnsupportedAirportError`를 발생시킨다.
8. 기본 test는 offline이어야 한다. 보통 test run에서 live traffic을 만들지 않는다.
9. 공개 enum은 string 호환성을 유지하기 위해 `StrEnum`을 사용한다.
10. 좌표는 WGS84 decimal degree이며 `krairport.Coordinate`를 쓴다. GeoJSON 순서가 필요하면 `as_geojson_position()`을 사용한다.
11. 주소는 provider가 명시적으로 준 주소 문자열만 `str | None`으로 보존한다. 공항 내부 위치 문자열은 주소와 분리한다.
12. 공개 응답 model은 Pydantic v2 기반 `KrairportModel`을 상속하고 frozen/extra forbid 설정을 유지한다.
13. 문서의 파일 경로는 `src/krairport/client.py`처럼 프로젝트 기준 상대 경로로 쓴다.
14. Python docstring과 설명 주석은 한글로 쓴다.
15. 이 worktree에서는 Git 명령을 WSL Git 대신 Windows Git(`git.exe`) 기준으로 사용한다.
16. Windows에서 `rg`가 권한 문제로 막히면 PowerShell `Get-ChildItem`/`Select-String -Encoding UTF8`을 fallback으로 쓴다.
17. 이미 검증된 sibling library 구현이 있으면 불필요한 wrapper를 만들지 말고 해당 pattern을 직접 반영한다.

## 초기 지원 endpoint

| Public method | Provider | Endpoint |
|---|---|---|
| `KrairportClient.departures()` | KAC | `flight-status/depart` |
| `KrairportClient.arrivals()` | KAC | `flight-status/arrival` |
| `KrairportClient.departures()` | IIAC | `getPassengerDeparturesDeOdp` 또는 `getPassengerDeparturesOdp` |
| `KrairportClient.arrivals()` | IIAC | `getPassengerArrivalsDeOdp` 또는 `getPassengerArrivalsOdp` |
| `KrairportClient.flight_status()` | KAC 또는 IIAC | KAC `flight-status` 전체 페이지, IIAC `getPassenger{Departures,Arrivals}DeOdp` 전체 페이지 |
| `KrairportClient.aircraft_assignments()` | KAC | `getFlightStatusAPLList` |
| `KrairportClient.parking_fees()` | KAC | `parkingfee` |
| `KrairportClient.parking_status()` | KAC | `parking-realtime-status/info` (15158681 GW) |
| `KrairportClient.parking_status()` | IIAC | `getTrackingParking` |
| `KrairportClient.arrival_congestion()` | IIAC | `getArrivalsCongestion` |
| `KrairportClient.passenger_forecast()` | IIAC | `getfPassengerNoticeIKR` |
| `KrairportClient.flight_schedules()` | KAC/IIAC | KAC `FlightScheduleList`, IIAC `PaxFltSched` |
| `KrairportClient.airport_facilities()` | KAC/IIAC | KAC `AirportFacilities`, IIAC `StatusOfFacility` |
| `KrairportClient.bus_routes()` | KAC/IIAC | KAC `AirportBusInfo`, IIAC `BusInformation` |
| `KrairportClient.taxi_status()` | KAC/IIAC | KAC `taxiWaitInfo`, IIAC `StatusOfTaxi` |
| `KrairportClient.world_weather()` | IIAC | `StatusOfPassengerWorldWeatherInfo` |
| `KrairportClient.service_destinations()` | IIAC | `StatusOfSrvDestinations` |
| `KrairportClient.kac_raw_items()` | KAC | 아직 model이 없는 KAC REST operation |
| `KrairportClient.iiac_raw_items()` | IIAC | 아직 model이 없는 B551177 REST operation |
| `KrairportClient.airport_metadata()` | local | bundled airport metadata |
| `KrairportClient.airports()` | local | provider/active filter가 적용된 airport metadata |
| `KrairportClient.nearest_airport()` | local | 가장 가까운 WGS84 공항 조회 |

Routing, parsing, model layer가 안정되기 전에는 scope를 넓히지 않는다. Coverage 판단은 `docs/api-coverage.md`를 기준으로 한다.

## 비동기와 TPS 계약

네트워크 작업과 debug는 await, 페이지 순회는 async for를 사용한다. 공통
AsyncTokenBucket은 기본 max_rps=5이며 통합 클라이언트의 KAC/IIAC가 같은 예산을 쓴다.
동기 facade나 장기 Async 별칭을 다시 만들지 않는다. 재시도와 redirect도 과금한다.

## 공개 API 규칙

```python
KrairportClient(
    kac_service_key=None,
    iiac_service_key=None,
    *,
    timeout=10.0,
    retries=3,
    max_retry_after=30.0,
    session=None,
)

KrairportClient.from_env(
    service_key_name="DATA_GO_KR_SERVICE_KEY",
)
```

모든 공개 검색 method는 IIAC 전용 혼잡도 API가 아닌 한 명시적 `airport_code`를 받아야 한다.

### Routing

- `ICN`은 IIAC로 보낸다.
- 그 외 지원 공항은 KAC로 보낸다.
- IIAC 전용 method는 `airport_code`를 무시하지 말고 필요 시 검증한다.
- 지원하지 않는 조합은 `UnsupportedAirportError`를 발생시킨다.

### Flight model 핵심 필드

KAC GW의 `masterflightid`는 선택 필드 `master_flight_id`로 보존한다. 시각이 같다는
이유만으로 서로 다른 운항을 공동운항으로 추정하지 않는다.
전체 조회에서 같은 방향의 `(fid, flight_id)` 반복은 예정시각이 바뀌어도 거부한다.
같은 `fid`의 다른 편명은 두 행 모두 명시적 공동운항이며 같은 비어 있지 않은
대표 편명·출도착 공항 코드·예정시각을 가질 때만 허용한다. 원본 날짜/방향이 있으면
조회 조건과 일치해야 하며, 수초 차이가 가능한 `fgenTime`은 일치 조건에 넣지 않는다.
두 행의 노선 일치만으로 충분하지 않다. 공동운항의 `fid` 재사용에는 요청 공항과
출발 조회의 출발 공항/도착 조회의 도착 공항이 같은지도 검사한다.

Provider별 필드명이 달라도 공개 model에는 `provider`, `airport_code`, `flight_id`, `flight_unique_id`, `direction`, `airline_name`, `airline_code`, `departure_airport_code`, `arrival_airport_code`, `scheduled_at`, `estimated_at`, `status_korean`, `status_english`, `terminal`, `gate`, `codeshare`, `raw`를 정규화해 담는다.

### 변환 정책

- 공항 코드, 항공편 번호, 고유 ID, gate/terminal 값은 문자열로 보존한다.
- schedule/estimated/changed timestamp는 KST `datetime`으로 변환한다.
- 주차 대수, 승객 수, 주차 요금, total count는 `int`로 변환한다.
- `Y`/`N` 계열 flag는 `bool | None`으로 변환한다.
- 온도, 풍속, 좌표, 비율은 `float`로 변환한다.
- 빈 문자열, 공백, `-`는 `None`으로 정규화한다.

## Provider별 요청 규칙

KAC `StatusOfFlights`, KAC `FlightStatusAPLList`, IIAC 상세 여객 항공편, IIAC 도착 혼잡도, IIAC 여객 예측 endpoint는 provider 문서의 parameter 이름을 그대로 사용한다. `airport_code`, `airport`, `schAirCode`, `f_id`, `flight_id`처럼 비슷한 이름을 임의로 합치지 않는다.

## HTTP와 parsing 규칙

1. Session/retry setup은 한 곳에 둔다.
2. Service key를 log에 남기지 않는다.
3. `429`, `500`, `502`, `503`, `504` 같은 transient error만 retry한다. 즉시 재호출하지 않고 지수 backoff +
   jitter, `Retry-After`를 존중하며 `max_retry_after`를 넘는 대기는 예외의 `retry_after`로 돌려준다.
4. KAC XML parsing은 parser layer에 모으고 client method에 흩뿌리지 않는다.
5. `items.item`이 단일 dict이든 list이든 같은 내부 list 형태로 정규화한다.
6. `raw` payload는 normalization 이후 보존하며 공개 표면 자체로 삼지 않는다.

## Exception 계층

```text
KrairportError
├── KrairportAuthError
├── KrairportRequestError
├── KrairportRateLimitError
├── KrairportNetworkError
├── KrairportServerError
├── KrairportParseError
└── UnsupportedAirportError
```

Provider별 특이 동작은 이 공통 exception으로 mapping한다.

## Test 규칙

필수 offline test는 provider routing, KAC/IIAC mismatch rejection, XML/JSON 단일·다중 item normalization, timestamp parsing, Windows timezone fallback, 공개 model type assertion, code-share boolean mapping, numeric conversion, result-code/HTTP error mapping, CLI JSON serialization, Pydantic validation/frozen dump, raw endpoint path validation, enum string compatibility, `Coordinate`/주소 문자열 직렬화, GeoJSON coordinate order, bundled airport metadata filter, nearest airport lookup을 포함한다.

Optional live test는 `live_kac` 또는 `live_iiac` marker를 사용하고 matching env var가 없으면 skip한다. 실시간 traffic/flight count처럼 변동성이 큰 값은 assert하지 않는다.

## 흔한 실수

- KAC 요금의 `parkingParkingName`, `parkingMaxAccount(d)`, `parkingHoli*`를
  누락하지 않는다. `ParkingFee`에서 양 차종의 평일·휴일 무료/기본/단위/최대요금을
  정규화하며, 없는 값은 `None`, 실제 `0`은 그대로 보존한다. 음수·소수 요금을 절삭하지 않는다.
  공휴일·무료 회차·24시간 적용 정책을 API 응답만으로 추정하여 모델에 넣지 않는다.

- GW 페이지의 누락 메타데이터를 0으로 바꿔 완전한 빈 결과처럼 반환하지 않는다.
  서버 응답 범위 확인과 SDK 품질 정책은 [GW 계약](docs/kac-flight-gateway.md)을 따른다.

- `ICN`을 일반 KAC 공항처럼 처리하지 않는다.
- 모든 endpoint가 JSON을 지원한다고 가정하지 않는다.
- `airport_code`, `airport`, `schAirCode`를 혼동하지 않는다.
- `flight_id`와 `f_id`를 혼동하지 않는다.
- `2400`을 day-boundary 없이 일반 시각으로 parsing하지 않는다.
- 주차 요금과 주차 현황을 같은 schema로 보지 않는다.
- 사용자에게 `terno`, `schAPLno` 같은 provider-native 이름을 그대로 노출하지 않는다.
- coverage를 주장할 때 `docs/api-coverage.md`를 함께 갱신한다.
- local absolute path를 문서에 쓰지 않는다.
- 영어 Python docstring/설명 주석을 다시 넣지 않는다.
- blocked `rg`를 반복하지 말고 PowerShell fallback으로 전환한다.
- debug UI fixture 저장 전 민감값 redaction을 거친다.

## 문서 갱신 규칙

- 사용자 API 변경: `README.md`
- endpoint scope, parameter 차이, model 규칙: `krairport-api.md`
- fixture/live marker 정책: `docs/testing.md`
- enum/type/coordinate 정책: `docs/coordinates-and-types.md`
- 사용자에게 보이는 failure의 known fix: `docs/troubleshooting.md`
- release-facing 변경: `CHANGELOG.md`
- 반복 실수: `docs/repeated-mistakes.md`

## Debug UI fixture 규칙

Streamlit과 UI 전용 의존성은 `krairport` package 밖에 둔다. `KrairportClient.debug()` 또는 `debug_*` helper로 `DebugRun`을 만들고, 생성된 case는 `tests/fixtures/{function}/{case}.json`에 저장한다. 기본 pytest replay는 외부 API를 호출하지 않고 `tests/runners.py`를 사용한다.

## 주차장 완결 집합 API

`await client.parking_raw_set(provider="kac", page_size=100, max_pages=10)`은 원천 total과
실제 페이지 수신을 검증한 `ParkingRawSet`을 반환한다. IIAC는 provider="iiac"를 쓴다.
기존 목록 API는 그대로다. [완결성·오류·상한 계약](docs/parking-full-set.md)을 참고한다.

## 수집 승인용 엄격한 현황 값

`parse_parking_snapshot_values(raw, provider="kac"|"iiac")`는 `ParkingSnapshotValues`로
총면수·점유면수·timezone-aware KST 관측시각을 반환한다. 숫자의 오류문자열/음수/bool/
소수/상한초과와 없거나 유효하지 않은 원천시각을 원문 없는 KrairportParseError로 거부한다.
기존 status API의 느슨한 숫자·시각 변환은 바꾸지 않는다. HTTP를 호출하지 않는 public
원천검증 함수이므로 수집 승인 전에 raw와 canonical 값의 대응을 확인할 수 있다.

IIAC의 엄격한 관측시각은 실제 `YYYYMMDDHHMMSS.000`도 허용한다. 공통 시간 파서는
소수부를 버리므로 엄격한 경계에서 비영 소수부를 넓게 허용하지 않는다. 초·KST·과거 날짜와
원문을 유지하고 잘못된 날짜·불가능한 시각·날짜만 있는 입력은 계속 거부한다.

## 주차 현황·요금의 엄격 해석(수집 소비자용)

HTTP를 호출하지 않는 공개 parser다. 원문은 오류 메시지에 넣지 않는다.

```python
from krairport import (
    parse_parking_observation, parse_parking_lot, parse_parking_capacity,
    parse_iiac_parking_fees, parse_kac_parking_fee, PARKING_SOURCE_URLS,
)

receipt = await client.parking_raw_set(provider="kac")
rows = [parse_parking_observation(item, provider="kac") for item in receipt.items]
fees = parse_iiac_parking_fees((await client.iiac_parking_fee_raw_set()).items)
```

- `parse_parking_observation(raw, provider=)` → `ParkingObservation(lot, total_spaces, occupied_spaces,
  observed_at, raw)`. 수치·시각은 `parse_parking_snapshot_values`와 같은 규칙이다. 관측시각 정밀도는 원천을 따른다:
  KAC `parkingGettime`은 초, IIAC `datetm`은 14자리(`…SS.000`)면 초, 12자리·`YYYY-MM-DD HH:MM`이면 분이다.
- `parse_parking_lot(raw, provider=)` → `ParkingLotRef`(수치·시각을 보지 않는 주차장 식별).
  KAC는 `aprKor`를 번들 공항표 한글명으로 대응하고(`aprEng`가 있으면 일치 검사), 실시간 명칭을 요금 원천 공식 명칭
  (`canonical_parking_name`, `KAC_PARKING_NAME_ALIASES`)으로 맞춘다. IIAC는 `floor` 앞 `T1`/`T2`와
  예약→장기→화물→단기 키워드로 `terminal`·`category`를 정한다. 미지 공항·명칭 누락·터미널/종류 없는 명칭은 오류다.
  미지 공항은 `KrairportUnknownAirportError`(`KrairportParseError` 하위)라 공항 범위로 거르는 소비자가 그 행만 건너뛸 수 있다.
- `parse_parking_capacity(raw, provider=)` → 원천이 보고한 총면수(정확히 0이면 폐쇄 신호).
- `parse_iiac_parking_fees(items)` → `list[IiacParkingFee]`. `ParkingChargeInfo`의 단기·장기·예약 표
  (`IIAC_PARKING_FEE_PROFILES`)만 해석하고 다른 `charid` 행은 건너뛴다. 필수 규칙(추가 단위·일 최대·있는 기본 설명·
  유효한 `datetime`)을 찾지 못할 때만 `KrairportParseError`이고, 그 밖의 설명은 건너뛰어 `skipped_descriptions`로
  세며 WARNING·`KrairportSchemaDriftWarning`을 낸다. `datetime`은 앞 14/12자리 숫자로 정규화한다(실응답은 12자리, 분).
- `KrairportClient.iiac_parking_fee_raw_set()`/`iiac_parking_fees()`: https 완결 조회. 원시 집합에도 형식 변경 감지
  (`IIAC_PARKING_FEE`, 2026-12-02 실응답으로 검증)를 건다.
- `parse_kac_parking_fee(raw, airport_code=)` → `ParkingFee`(`parking_fees()`와 같은 규칙).
- `PARKING_SOURCE_URLS`: `kac_parking`·`kac_parking_fee`·`iiac_parking`·`iiac_parking_fee` 원천 URL(감사 라벨용).

KAC 주차 `parking_status`/`parking_raw_set`은 공식 15158681의 HTTPS `/info`만 사용한다.
운항·요금 등 다른 서비스 base를 일괄 치환하지 않는다. Catalog 식별자를 유지해도 실제
활용신청 URL은 15158681로 정정한다. 합성 메타/행과 실제 공개 필드 투영 fixture를 구분하며,
권한 오류를 0행 성공으로 바꾸거나 SDK mock 통과를 운영 수집 성공으로 보고하지 않는다.
