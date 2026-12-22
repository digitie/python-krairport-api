## 미배포 — 주차 현황·요금의 엄격 해석 공개 API

- `parse_parking_observation`/`parse_parking_lot`/`parse_parking_capacity`와 `ParkingObservation`·
  `ParkingLotRef`를 추가했다. KAC는 `aprKor`를 번들 공항표의 한글명으로 공항 코드에 대응하고
  (`aprEng`가 있으면 일치 검사), 실시간 명칭을 요금 원천 공식 명칭으로 맞춘다
  (`KAC_PARKING_NAME_ALIASES`). IIAC는 `floor`에서 T1/T2 터미널과 단기·장기·예약·화물 종류를 해석한다.
  누락·미지 공항·터미널 없는 명칭·미지 종류는 `KrairportParseError`이며 0·현재시각·기본 명칭으로 바꾸지 않는다.
- IIAC 주차요금 `ParkingChargeInfo/getParkingChargeInformation`을 typed로 지원한다:
  `parse_iiac_parking_fees`·`IiacParkingFee`·`KrairportClient.iiac_parking_fees()`·
  `iiac_parking_fee_raw_set()`(주차 현황과 같은 완결성 검증, https). 단기·장기·예약 표(`FB/NF0000000{1,2,3}`)만
  해석하고 다른 `charid` 행은 설명을 보기 전에 건너뛴다. 필수 규칙(추가 단위·일 최대·있는 기본 설명·유효한
  `datetime`)을 찾지 못할 때만 오류이고, 모르는 설명·중복·여분의 최대 행은 건너뛰어 `skipped_descriptions`로 세고
  경고한다. `datetime`은 앞 14/12자리 숫자로 정규화한다. 2026-12-02 실응답 35행(15개 표)으로 확인했다.
- 미지 KAC 공항은 `KrairportUnknownAirportError`(`KrairportParseError` 하위)다. 필드 누락과 구분해 범위 필터가 그 행만 건너뛸 수 있다.
- `parse_kac_parking_fee`로 KAC 요금 원문 한 행을 `parking_fees()`와 같은 규칙으로 해석한다.
- `PARKING_SOURCE_URLS`로 주차 현황·요금 원천 URL을 공개한다(감사 라벨용).
- IIAC 요금 응답에도 공용 형식 변경 감지(`_drift.py`)를 건다(`IIAC_PARKING_FEE` 표, 실응답 검증).
  원시 집합 `iiac_parking_fee_raw_set()`에서도 검사한다.

## 미배포 — 원천 형식 변경 감지

- 모델 메서드가 응답(페이지)마다 operation별 "모델 필드 → 원천 키" 표를 확인해, 필드의 원천 키가 모든 행에서
  사라지면 `krairport` logger WARNING을 남기고 `KrairportSchemaDriftError`(`KrairportParseError` 하위)를 낸다.
  실응답으로 확인하지 못한 필드(`[미검증]`)만 사라지면 `KrairportSchemaDriftWarning` 경고만 낸다.
  생성자 인자 `schema_drift="raise"|"warn"`(기본 raise, 하위 클라이언트를 주입해도 값 검사).
- IIAC `parking_status`가 실응답 키(`floor`=이름, `parking`=점유, `parkingarea`=면수)를 읽도록 고쳤다. 전에는
  `occupied`·`capacity`가 늘 None이었고 `parking_area`에 점유 대수가 들어갔다.
- 2026-12-02 실응답 표본을 `tests/data/live_20261202/`에 두고, 옛 손수 만든 KAC 출도착 fixture를 실응답 형태로 바꿨다.

## 미배포 — KAC 주차요금 필드 정합성

- 실제 주차장 이름과 일 최대요금 필드의 우선순위를 고치고, `ParkingFee`에 양 차종의
  무료시간·추가 단위요금·휴일 전체 요금을 추가했다. 기존 생성자는 유지한다.
- 누락과 실제 `0`을 구분하며 음수·소수 요금을 정상 값으로 절삭하지 않는다.

## 수집 승인용 주차장 값 검증 추가

- parse_parking_snapshot_values/ParkingSnapshotValues로 원문 오류를 현재시각/0으로 바꾸지 않는다. 기존 API는 유지한다.

# 주차장 완결 raw 집합 추가

- public parking_raw_set과 ParkingRawSet으로 total·페이지·수신량·중복·상한을 검증한다. 기존 API는 유지한다.

# Changelog

## 미배포 — 재시도 backoff와 Retry-After

- HTTP 429·5xx와 네트워크 예외의 재시도가 지연 없이 즉시 다시 호출하던 것을 지수 backoff + jitter로 바꿨다
  (n번째 재시도 전 `min(8, 0.5 * 2**n)`초의 50~100%). 재시도 횟수(`retries`)와 토큰 과금 규칙은 그대로다.
- 429/503의 `Retry-After`(초·HTTP-date)를 존중한다. `max_retry_after`(기본 30초, 클라이언트 생성자 인자)를
  넘으면 기다리지 않고 `KrairportRateLimitError`/`KrairportServerError`를 올리며 `retry_after` 속성에 초를 싣는다.

## 미배포 — IIAC 하루 출도착 전체 조회

- `IiacClient.flight_status()`와 통합 `KrairportClient.flight_status(airport_code, searchday)`를 추가했다.
  인천 DeOdp 출발·도착을 예정시각 기준(`inqtimechcd=S`)으로 페이지 끝까지 읽는다. 봉투·페이지 이탈과
  다시 읽어도 바뀌는 페이지는 `KrairportParseError`, 행 하나의 이탈은 그 행만 버리고 센다.
- `FlightStatusReport`·`flight_status_report()`: 버린 행·값을 비운 행·대표 없는 판매편·다시 읽기 수를 돌려준다.
  `strict=True`면 행 이탈도 실패다.
- DeOdp `codeshare`(`Master`/`Slave`)·`masterflightid`·`airportCode`·`remark`·`typeOfFlight`·`fid`를
  `Flight`에 정규화한다. 공동운항 행은 병합하지 않는다. 기존 `departures()`/`arrivals()`는 그대로다.
- 2026-12-02 인천 실제 응답의 부분 집합을 회귀 fixture로 추가했다(`docs/iiac-flight-status.md`).
- 형식 변경 감지(#17)에 연결했다: 새 검증 표 `IIAC_FLIGHT_STATUS`(실응답 2,345행으로 확인한 11개 키)로 페이지마다
  검사하고, 키가 페이지 전체에서 사라지면 행 이탈이 아니라 `KrairportSchemaDriftError`다.
- `KrairportRateLimitError.provider_code`: 공공데이터 GW `22`(일일 호출량)와 `23`(초당 제한)을 구별한다.
  HTTP 429처럼 코드가 없으면 `None`. GW 23의 메시지를 "초당 호출 제한"으로 바로잡았다.

## 미배포 — KAC 운항 GW

- 공동운항의 `fid` 공유를 중복 페이지로 오판해 전체 조회가 실패하던 오류를 수정했다.
  서로 다른 편명·대표 편명·원본은 보존하며 실제 중복과 모순된 공동운항은 계속 거부한다.
  두 행의 노선이 같아도 요청 공항의 조회 방향과 어긋나는 공동운항은 허용하지 않는다.

- `Flight.master_flight_id`로 GW의 공동운항 대표 편명을 정규화한다. 소비자가 동일 시각의
  별개 운항을 합치지 않고 공동운항 마커를 묶을 수 있다.

- GW 오류를 빈 목록으로 반환하지 않고 인증/쿼터 예외로 분류한다. 항공편 파싱 오류의
  원시 값 노출, 예정시각 변경 시 동일 fid 중복, 날짜만 있는 운항시각 수용을 차단했다.

- 출도착을 공식 GW 15158625로 전환하고 `flightid`/`arrvAirportCode` 별칭을 반영했다.
- `KacClient.flight_status()`가 페이지 누락·반복·변경·예산 소진을 오류로 구분한다.
- `Flight`에 공항명과 노선 구분을 선택 필드로 추가했다. IIAC/주차/ODCloud raw는 그대로다.
- 신규 승인 후 청주 출·도착 105건 실제 조회 성공. 소비자 운영 배포 완료를 뜻하지 않는다.

## 미배포 — 비동기/TPS 전환

- 통합/KAC/IIAC 클라이언트를 비동기 전용으로 통합하고 debug와 CLI/UI를 전환했다.
- max_rps/공유 AsyncTokenBucket으로 두 공급자·재시도·redirect 송신 예산을 통합했다.
- 주입된 HTTP 세션은 호출자가 닫으며, 종료된 클라이언트는 추가 송신을 거부한다.

## Unreleased

- Python 기준을 3.12로 올렸다(`requires-python >=3.12`). 쓰는 앱이 모두 3.12다. CI도 3.12 하나로 돌린다. 공개 API와 해석 결과는 그대로다.
- HTTP transport를 `requests`에서 `httpx` 기반 sync/async client로 전환.
- `AsyncKrairportClient`, `KrairportClient.aio()`, context manager, `KrairportConfig` 추가.
- `from_env()`가 process env와 로컬 `.env` / `.env.local`의 서비스키를 공백 제거 후 로드하도록 보강.
- `python-krtour-map` 연동을 위해 `PROVIDER_NAME`, `PaginatedResult`, `iter_pages(...)`, provider raw 보존 계약을 문서화.

- `DebugRun`, `KrairportClient.debug()`, fixture replay runner, Streamlit debug UI fixture writer 문서와 테스트 추가
- `api_catalog()`와 서비스키 신청 링크 포함 API 카탈로그 추가

- 배포/저장소 이름을 `python-krairport-api`, import 패키지 이름을 `krairport`로 정리하고 `src/krairport` 레이아웃으로 이동
- `python-kraddr-base` 런타임 의존성을 제거하고 좌표 public surface를 `krairport.Coordinate`로 이관
- 시설 주소 public surface를 외부 주소 DTO 없이 `str | None`으로 단순화

## 0.1.0 - 2026-04-30

- `README.md` 작성
- `krairport-api.md` 작성
- `SKILL.md` 작성
- `docs/testing.md`, `docs/repeated-mistakes.md`, `docs/troubleshooting.md` 추가
- `KrairportClient`, KAC/IIAC provider adapter, HTTP 계층, XML/JSON item 정규화 구현
- `Flight`, `AircraftAssignment`, `ParkingFee`, `ParkingAreaStatus`, `ArrivalCongestion`, `PassengerForecast` 모델 추가
- KST datetime 파서, 과학적 표기 timestamp 처리, Windows `tzdata` fallback 추가
- CLI 엔트리포인트 추가
- KAC 스케줄, 주차현황, 시설, 버스, 제주 택시대기 API 추가
- IIAC 스케줄, 취항도시, 기상, 택시, 버스, 시설 API 추가
- KAC/IIAC raw item access 추가
- KAC 공식 서비스 목록과 IIAC 공공데이터포털 변경 공지를 반영한 API 커버리지 문서 추가
- 외부 프로그램 연동용 `StrEnum`, type alias, WGS84 `Coordinate`, 공항 메타데이터 레지스트리 추가
- public 응답 모델을 Pydantic v2 `BaseModel` 기반 immutable 모델로 전환
- `AGENTS.md` 추가, 문서 경로 상대 표기와 Python 내부 문서 한글 작성 규칙 반영
- Windows 작업 환경의 `rg` 권한 문제와 PowerShell UTF-8 출력 깨짐 대응 규칙 문서화
- fixture 기반 테스트 74개 추가, coverage fail-under 85 기준 통과
## 미배포 — IIAC 주차 관측의 0 밀리초 표기

- 수집 승인용 `parse_parking_snapshot_values()`가 실제 IIAC의
  `YYYYMMDDHHMMSS.000`을 같은 초의 KST 관측으로 허용한다. 원문의 초·과거 날짜를 보존한다.
- 비영 소수부를 절삭하지 않으며 잘못된 날짜/시각·날짜만 있는 입력은 계속 거부한다.
  기존의 느슨한 status/공통 시간 파서·KAC·HTTP·완결 집합 계약은 변경하지 않는다.

## 미배포 — KAC 주차 현황 GW

- `parking_status()`/`parking_raw_set()`의 KAC 주차 요청만 공식 15158681의 HTTPS `/info`로
  전환했다. 기존 인자·provider 경계·페이지 완결성·인증 오류 계약은 유지한다.
- 실제 GW의 주차장 이름·분리된 날짜/시각을 typed 현황에 보존한다. Catalog consumer 식별자는
  유지하면서 표시 서비스·operation·endpoint·활용신청 안내를 실제 계약으로 정정했다.
- 공식 계약과 등록 뒤 공개 검증 필드 투영을 오프라인 재생한다. 다른 서비스 경로·SDK 의존성·
  운영 수집/배포는 바꾸지 않는다.
