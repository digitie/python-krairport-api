# krairport API 명세

## 2026-12-02 IIAC 하루 출도착 전체 조회

`IiacClient.flight_status()`와 공항별로 KAC/IIAC를 고르는 `KrairportClient.flight_status()`를 추가했다.
DeOdp 행의 `codeshare`(`Master`/`Slave`)는 행의 역할이고 `masterflightid`는 판매편의 대표 운항편이다.
`airport`/`airportCode`는 상대 공항이며 인천 쪽은 `ICN` 코드만 채운다. 계약과 근거는
[IIAC 하루 출도착](docs/iiac-flight-status.md)을 따른다.

## 2026-09-29 KAC GW 계약

KAC 출도착은 `https://apis.data.go.kr/B551178/flight-status/depart` 및 `/arrival`이다.
`KacClient.flight_status()`의 페이지 정합성/호출 예산과 새 선택 모델 필드는
[GW 계약](docs/kac-flight-gateway.md)을 따른다. 기존 ODCloud raw는 그대로이며
이를 GW로 조용히 대체하지 않는다. 아래 과거 `StatusOfFlights` 주소는 사용하지 않는다.

GW 전체 조회는 같은 방향 내 `(flight_unique_id, flight_id)`를 식별자로 쓴다.
동일 고유 ID의 서로 다른 편명은 명시적 공동운항 관계와 대표 편명·노선·예정시각의
일치를 검증하고 개별 `Flight`로 반환한다. 공동운항 재사용을 허용할 때는 출발 조회의
출발 공항 또는 도착 조회의 도착 공항이 요청 공항과 같아야 한다.
`raw`와 `master_flight_id`는 보존한다.
고유 ID가 없는 경우 기존 `(flight_id, scheduled_at)` 대체 식별자는 유지한다.

## DebugRun / fixture 생성 API

디버그 UI와 fixture replay를 위해 `src/krairport/debug.py`를 public 보조 API로 둡니다.

```python
from krairport import DebugRun, KrairportClient

async with KrairportClient.from_env() as client:
    run: DebugRun = (await client.debug("departures", airport_code="GMP", searchday="20260430"))
```

지원 함수 이름은 `departures`, `arrivals`, `aircraft_assignments`, `parking_fees`,
`parking_status`, `arrival_congestion`, `passenger_forecast`, `flight_schedules`,
`airport_facilities`, `bus_routes`, `taxi_status`,
`world_weather`, `service_destinations`, `kac_raw_items`, `iiac_raw_items`입니다.

`DebugRun`은 `input`, `request`, `response`, `parsed`, `processed`, `trace`, `error`를
분리합니다. fixture 저장 시 `serviceKey`, `Authorization`, `api_key`,
access/refresh token 계열 값은 `<REDACTED>`로 마스킹합니다.

`tests/test_generated_fixtures.py`는 `tests/fixtures/*/*.json`을 읽어 외부 API 호출 없이
replay 테스트를 수행합니다. 자세한 포맷은 `docs/debug-fixtures.md`를 기준으로 합니다.

`api_catalog(function_name=None, provider=None)`는 지원 API 카탈로그를 반환합니다.
카탈로그 항목에는 `dataset_name`과 `service_key_url`이 포함되어 UI에서 데이터셋명을
사람이 읽기 쉬운 이름으로 표시하고 공공데이터포털 활용신청 페이지를 연결할 수 있습니다.

`krairport`는 한국공항공사(KAC)와 인천국제공항공사(IIAC) OpenAPI를 통합하는 Python 라이브러리입니다. 이 문서는 `0.1.0` 구현과 이후 확장의 public API, 공급자 라우팅, 타입 변환, 테스트 기준을 고정하기 위한 명세입니다.

## 1. 범위

`0.1.0` 범위는 다음 도메인을 포함합니다.

1. 운항 조회
2. 주차 정보
3. 인천공항 혼잡도/승객예고
4. 공항 교통/시설/취항지/기상
5. 외부 프로그램용 enum/type/좌표/공항 메타데이터

초기 지원 엔드포인트:

| Domain | Provider | Operation | 비고 |
|---|---|---|---|
| 항공편 출발 | KAC | `flight-status/depart` | 전국공항(인천 제외) |
| 항공편 도착 | KAC | `flight-status/arrival` | 전국공항(인천 제외) |
| 항공기 기종/등록번호 | KAC | `getFlightStatusAPLList` | KAC 운항조회 보강용 |
| 주차요금 | KAC | `parkingfee` | XML-only |
| 주차현황 | KAC | `B551178/parking-realtime-status/info` | 공식 15158681 GW, XML 명시 |
| 여객편 당일 도착 | IIAC | `getPassengerArrivalsOdp` | 당일 운항 |
| 여객편 당일 출발 | IIAC | `getPassengerDeparturesOdp` | 당일 운항 |
| 여객편 상세 도착 | IIAC | `getPassengerArrivalsDeOdp` | D-3 ~ D+6 |
| 여객편 상세 출발 | IIAC | `getPassengerDeparturesDeOdp` | D-3 ~ D+6 |
| 주차현황 | IIAC | `getTrackingParking` | T1/T2 주차장별 |
| 입국장 혼잡도 | IIAC | `getArrivalsCongestion` | 현재시간 기준 -2h ~ +2h |
| 승객예고 | IIAC | `getfPassengerNoticeIKR` | 조회일과 다음날 |
| 정기운항 스케줄 | KAC/IIAC | KAC `FlightScheduleList`, IIAC `PaxFltSched` | 국내/국제, 도착/출발 |
| 공항시설/상업시설 | KAC/IIAC | KAC `AirportFacilities`, IIAC `StatusOfFacility` | 시설명/층/위치/주소 |
| 버스 | KAC/IIAC | KAC `AirportBusInfo`, IIAC `BusInformation` | 노선/요금/승차장 |
| 택시 | KAC/IIAC | KAC `taxiWaitInfo`, IIAC `StatusOfTaxi` | 제주 택시대기, 인천 택시출차 |
| 세계날씨 | IIAC | `StatusOfPassengerWorldWeatherInfo` | 상대 공항 기상 |
| 취항도시 | IIAC | `StatusOfSrvDestinations` | 도시/공항 코드 |

## 2. 공급자 불변조건

### 2.1 한국공항공사 (KAC)

- Base service list: `https://openapi.airport.co.kr/service`
- 주요 REST base:
  - `https://openapi.airport.co.kr/service/rest/StatusOfFlights`
  - `https://openapi.airport.co.kr/service/rest/FlightStatusAPLList`
  - `https://openapi.airport.co.kr/service/rest/AirportParkingFee`
- 인증 파라미터: `serviceKey`
- 응답 형식:
  - 운항 현황: XML + 일부 JSON 문서화
  - 항공기 기종/등록번호: XML
  - 주차요금: XML
- 공항 범위: **인천공항 제외**

### 2.2 인천국제공항공사 (IIAC)

- Base service family: `https://apis.data.go.kr/B551177/...`
- 인증 파라미터: `serviceKey`
- 응답 형식: JSON + XML
- 공항 범위: **인천공항 전용**
- 추가 공통 파라미터: `type=json|xml`

### 2.3 라우팅 규칙

- `ICN` 요청은 IIAC만 허용
- `ICN` 이외 공항의 운항/주차요금 요청은 KAC 우선
- `parking_status`는 `ICN`이면 IIAC, 그 외 KAC 공항이면 KAC
- `arrival_congestion`, `passenger_forecast`는 IIAC 전용
- 잘못된 기관-공항 조합은 `UnsupportedAirportError`

## 3. Public API 설계

### 3.1 상위 클라이언트

```python
KrairportClient(
    kac_service_key: str | None = None,
    iiac_service_key: str | None = None,
    *,
    timeout: float = 10.0,
    retries: int = 3,
    max_retry_after: float = 30.0,
    session: httpx.AsyncClient-compatible object | None = None,
)

KrairportClient.from_env(
    service_key_name: str = "DATA_GO_KR_SERVICE_KEY",
    env_file: str | None = None,
)

```

통합/공급자 클라이언트는 비동기 전용이며 async context manager와 await 조회를 제공합니다.
기존 동기 facade와 Async 별칭은 제거했습니다. 예제는 async 함수 안에서 실행합니다.

```python
from krairport import KrairportClient

async with KrairportClient.from_env() as client:
    rows = (await client.departures(airport_code="GMP"))

async with KrairportClient.from_env() as client:
    rows = await client.world_weather(direction="arrival", airport_code="ICN")
```

`from_env()`는 process env를 먼저 보고, 없으면 현재 작업 디렉터리와 상위 디렉터리의
`.env` / `.env.local`에서 `DATA_GO_KR_SERVICE_KEY`를 찾습니다. 복사/붙여넣기 과정에서 들어간
앞뒤 공백과 따옴표는 서비스키로 사용하기 전에 제거합니다.

`python-krtour-map` 호환성 기준:

- provider public client를 직접 호출할 수 있어야 하며 별도 wrapper/adapter를 요구하지 않습니다.
- 모든 typed response model은 `raw`를 보존하거나 `model_dump(mode="json")`으로 원문 추적이 가능해야 합니다.
- page 기반 수집은 `iter_pages(fetch_page, page_no=..., num_of_rows=..., max_pages=...)`를 사용합니다.
- `PROVIDER_NAME == "python-krairport-api"`를 canonical provider name으로 노출합니다.

### 3.2 운항

```python
def departures(
    self,
    *,
    airport_code: str,
    searchday: str | None = None,
    from_time: str | None = None,
    to_time: str | None = None,
    flight_id: str | None = None,
    flight_unique_id: str | None = None,
    airline_code: str | None = None,
    line: str | None = None,
    lang: str = "K",
    use_detailed: bool | None = None,
    page_no: int = 1,
    num_of_rows: int = 10,
) -> list[Flight]: ...

def arrivals(...same shape...) -> list[Flight]: ...
```

정책:

- `airport_code="ICN"`이면 IIAC
- `airport_code!="ICN"`이면 KAC
- `use_detailed`:
  - `True`: IIAC는 `DeOdp`
  - `False`: IIAC는 당일 `Odp`
  - `None`: `searchday`가 오늘이면 `Odp`, 그 외 `DeOdp`

### 3.3 KAC 항공기 기종/등록번호

```python
def aircraft_assignments(
    self,
    *,
    airport_code: str | None = None,
    sch_st_time: str | None = None,
    sch_ed_time: str | None = None,
    flight_id: str | None = None,
    flight_unique_id: str | None = None,
    aircraft_registration: str | None = None,
    aircraft_type: str | None = None,
    line: str | None = None,
    page_no: int = 1,
    num_of_rows: int = 10,
) -> list[AircraftAssignment]: ...
```

### 3.4 주차

```python
def parking_fees(
    self,
    *,
    airport_code: str | None = None,
) -> list[ParkingFee]: ...

def parking_status(
    self,
    *,
    airport_code: str = "ICN",
    page_no: int = 1,
    num_of_rows: int = 100,
) -> list[ParkingAreaStatus]: ...
```

### 3.5 혼잡도 / 승객예고

```python
def arrival_congestion(
    self,
    *,
    terminal: str | None = None,   # T1, T2
    airport: str | None = None,    # 출발지 공항 IATA
    page_no: int = 1,
    num_of_rows: int = 100,
) -> list[ArrivalCongestion]: ...

def passenger_forecast(
    self,
    *,
    selectdate: int = 0,  # 0=today, 1=tomorrow
    page_no: int = 1,
    num_of_rows: int = 100,
) -> list[PassengerForecast]: ...
```

### 3.6 공항 메타데이터 / 좌표

```python
def airport_metadata(self, airport_code: str) -> AirportMetadata: ...

def airports(
    self,
    *,
    provider: ProviderLike | None = None,
    active: bool | None = None,
) -> tuple[AirportMetadata, ...]: ...

def nearest_airport(
    self,
    coordinate: Coordinate | tuple[float, float],
    *,
    provider: ProviderLike | None = None,
    active: bool | None = True,
) -> AirportMetadata | None: ...
```

정책:

- 번들 좌표는 WGS84 decimal degrees를 표준으로 둡니다.
- 좌표 public surface는 `krairport.Coordinate`를 사용합니다.
- `Coordinate.as_tuple()`은 public DTO 순서인 `(latitude, longitude)`이고, `Coordinate.as_geojson_position()`은 GeoJSON 표준인 `(longitude, latitude)`입니다.
- UI나 사람이 읽는 순서는 `Coordinate.as_lat_lon()`으로 `(latitude, longitude)`를 명시합니다.
- `Airport`, `Provider`, `Direction`은 모두 `StrEnum`이므로 문자열 비교와 JSON 직렬화가 가능합니다.
- 타입 alias는 `krairport.types`에서 public API로 제공합니다.

### 3.7 누락/확장 API raw access

typed 모델로 고정하지 않은 공식 엔드포인트는 다음으로 접근합니다.

```python
(await client.kac_raw_items("noise", "getNoise", {"pageNo": 1}))
(await client.iiac_raw_items("ShtbusInfo", "getShtbusInfo", {"pageNo": 1}))
```

`service`와 `operation`은 영문/숫자/underscore만 허용합니다.

## 4. 모델 규칙

모든 public 모델은:

- Pydantic v2 `BaseModel` 기반의 `KrairportModel` 상속
- `ConfigDict(frozen=True, extra="forbid")`
- 공급자 원본 스키마를 그대로 흘리지 않음
- 디버깅용 `raw: RawRecord`는 유지하되 기본값은 빈 mapping
- provider/direction은 public 표면에서 `Provider`, `Direction` enum 사용
- 좌표는 `Coordinate | None`으로 표준화
- 주소는 `str | None`으로 보존하고 공항 내부 위치 문자열과 분리
- JSON 직렬화는 `model_dump(mode="json")`, `model_dump_json()`, `to_dict()`, `to_json()` 사용

필수 모델:

```text
Flight
AircraftAssignment
ParkingFee
ParkingAreaStatus
ArrivalCongestion
PassengerForecast
AirportMetadata
Coordinate
KrairportModel
```

### 주차요금 필드

`ParkingFee`의 기존 소형/대형 기본시간·기본요금·일 최대요금에 더해
각 차종의 `free_minutes`, `unit_minutes`, `unit_fee`와
`holiday_free_minutes`, `holiday_basic_minutes`, `holiday_basic_fee`,
`holiday_unit_minutes`, `holiday_unit_fee`, `holiday_daily_max_fee`를
`small_`/`large_` 접두어로 제공합니다. 새 필드와 `airport_name`은 모두 기본값 `None`입니다.

KAC `parkingParkingName`을 주차장 이름의 첫 번째 출처로,
`parkingMaxAccount`/`parkingMaxAccountd`를 일 최대요금의 첫 번째 출처로 사용합니다.
이전 `parkingName`/`parkingArea`/`parkingDiv`, `parkingDayMaxAccount(d)`/
`parkingOneDayAccount(d)`는 값이 없을 때만 사용합니다. 휴일은 `parkingHoli*`에서
읽으며 평일 값으로 휴일 필드를 추정하지 않습니다. 정수형 원/분만 허용합니다.
잘못된 천단위 쉼표 표기는 원문을 보존하며 `None`으로 처리합니다. 정상적인 세 자리
천단위 묶음과 쉼표 없는 정수만 정규화합니다.
음수·소수·비수치는 파싱 오류입니다. `raw`와 기존 공항 라우팅은 그대로 유지합니다.

## 5. 타입 변환 규칙

### 5.1 날짜/시간

- `searchday`: 조회 파라미터이므로 `str` 유지 (`YYYYMMDD`)
- `from_time`, `to_time`: 조회 파라미터이므로 `str` 유지 (`HHMM`)
- 일정/변경 시각:
  - `YYYYMMDDHHMM`
  - `YYYYMMDDHHMMSS`
  - 과학적 표기 문자열 (`2.02112E+11`)
  를 모두 파싱해 `Asia/Seoul` timezone-aware `datetime`으로 변환

### 5.2 숫자

- 승객수, 요금, 총면수, 주차대수: `int`
- 비율/거리/기온/풍속/소수값이 있는 경우만 `float`
- 빈 문자열, 공백, `-`: `None`

### 5.3 Enum / type alias

- `Provider`: `kac`, `iiac`
- `Direction`: `arrival`, `departure`
- `Airport`: 지원 IATA 공항코드
- `AirportCodeLike`: `str | Airport`
- `ProviderLike`: `str | Provider`
- `DirectionLike`: `str | Direction`

모든 enum은 `StrEnum`으로 구현해 기존 문자열 기반 코드와 호환합니다.

### 5.4 좌표

- 내부 표준: WGS84 decimal degrees
- public 좌표 타입: `krairport.Coordinate`
- 저장/거리계산/GeoJSON 순서: `(longitude, latitude)`
- UI용 위도 우선 순서: `as_lat_lon()`의 `(latitude, longitude)`
- DMS 문자열과 `N/E/S/W` hemisphere는 decimal degrees로 변환
- 범위 밖 위도/경도는 `ValueError`

### 5.5 주소

- public 주소 타입: `str | None`
- provider row 주소 필드는 문자열로 보존
- 공항 내부 위치 문자열은 주소로 추정하지 않고 `AirportFacility.location`에 유지
- 자유 주소 문자열만으로 법정동코드를 임의 추정하지 않음

### 5.6 문자열 유지 규칙

다음 값은 절대 `int`로 바꾸지 않습니다.

- 공항코드 `ICN`, `GMP`
- 편명 `7C1101`
- 편명 UNIQ 코드 `2023032800000004944564`
- 터미널 `T1`, `T2`
- 입국장 게이트 `A`, `B`, `C`, `D`, `E`, `F`

## 6. 공급자별 파라미터 차이

### 6.1 KAC 운항

KAC `StatusOfFlights` WADL 기준:

- 공통:
  - `searchday`
  - `from_time`
  - `to_time`
  - `airport_code`
  - `f_id`
  - `flight_id`
  - `line`
  - `serviceKey`
  - `pageNo`
  - `numOfRows`
- 도착 전용 추가:
  - `airport`
  - `dep_airport_code`
  - `dep_airport`
  - `fgenTime`
- 출발 전용 추가:
  - `airport`
  - `arr_airport_code`
  - `arr_airport`
  - `fgenTime`

### 6.2 KAC 항공기 기종/등록번호

- `schStTime`
- `schEdTime`
- `schAirCode`
- `schFID`
- `schFln`
- `Line`
- `schAPLno`
- `schAPM`
- `serviceKey`
- `pageNo`
- `numOfRows`

### 6.3 IIAC 상세 여객편

- `serviceKey`
- `pageNo`
- `numOfRows`
- `type`
- `searchday`
- `from_time`
- `to_time`
- `airport_code`
- `f_id`
- `flight_id`
- `lang`
- `inqtimechcd`

`inqtimechcd`:

- `E`: 변경/예정시간 기준
- `S`: 스케줄 시간 기준

`lang`:

- `K`: 한국어
- `E`: 영어
- `C`: 중국어
- `J`: 일본어

### 6.4 IIAC 입국장 혼잡도

- `serviceKey`
- `numOfRows`
- `pageNo`
- `terno`
- `airport`
- `type`

### 6.5 IIAC 승객예고

- `selectdate`
- `type`
- `serviceKey`
- `numOfRows`
- `pageNo`

## 7. HTTP 계층 규칙

- HTTP transport는 `httpx.AsyncClient` 기반입니다.
- KAC/IIAC를 분리한 provider adapter를 둡니다.
- 재시도는 `429`, `500`, `502`, `503`, `504`와 네트워크 예외만 허용합니다.
- 재시도는 즉시 다시 호출하지 않습니다. n번째 재시도 전 `min(8, 0.5 * 2**n)`초의 50~100%(jitter)를
  기다립니다. `Retry-After`(정수 초 또는 HTTP-date)가 있으면 그 값과 backoff 중 큰 쪽을 기다립니다.
- `Retry-After`가 `max_retry_after`(기본 30초)를 넘으면 기다리지 않고 바로 `KrairportRateLimitError`
  (429) 또는 `KrairportServerError`(503 등)를 올립니다. 두 예외의 `retry_after` 속성(초, 없으면 `None`)으로
  호출자가 자기 예약을 정합니다. 마지막 시도의 429/5xx도 같은 속성을 싣습니다.
- 인증 오류는 재시도하지 않습니다.
- 서비스키는 로그에 남기지 않습니다.
- IIAC는 가능하면 `type=json` 우선 요청합니다.
- KAC XML 응답은 `_xml.py` 한 곳에서만 파싱합니다.
- Windows에서 `ZoneInfo("Asia/Seoul")`가 실패할 수 있으므로 `tzdata`를 의존성에 포함하고, 런타임에는 UTC+9 fallback을 둡니다.

## 8. 예외 계층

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

매핑 원칙:

- HTTP 401/403 -> `KrairportAuthError`
- HTTP 429 -> `KrairportRateLimitError`
- HTTP 5xx -> `KrairportServerError`
- XML/JSON 파싱 실패 -> `KrairportParseError`
- 지원하지 않는 기능/공항 조합 -> `UnsupportedAirportError`
- 잘못된 파라미터 조합 -> `KrairportRequestError`

## 9. 테스트 규칙

기본 오프라인 테스트:

- 공항코드 -> provider 라우팅
- `ICN`이 KAC로 가지 않는지 검증
- KAC XML `items.item` 단일 dict / list 정규화
- IIAC JSON `items.item` 단일 dict / list 정규화
- 과학적 표기 시간 파싱
- `Flight` 공통 필드 정규화. KAC GW `masterflightid`는 선택 문자열
  `master_flight_id`로 보존하며 없는 관계를 추정하지 않는다.
- KAC `aircraft_assignments`의 등록번호/기종 매핑
- IIAC `arrival_congestion`의 인원수 타입 변환
- `passenger_forecast`의 구역별 합계 필드 변환
- CLI JSON 직렬화와 public export
- coverage gate: `--cov=krairport --cov-fail-under=85`
- API 커버리지 문서: `docs/api-coverage.md`
- enum/type/좌표 표준화: `docs/coordinates-and-types.md`
- 좌표 DMS/decimal 변환, GeoJSON 순서, 근접 공항 계산

Live 테스트:

- `@pytest.mark.live_kac`
- `@pytest.mark.live_iiac`
- 키가 없으면 skip
- 값 자체보다 응답 shape/type만 검증

## 10. 반복 실수 금지 규칙

1. `ICN`을 KAC 공항처럼 처리하지 않습니다.
2. KAC XML 응답을 JSON처럼 가정하지 않습니다.
3. `airport_code`, `schAirCode`, `airport`를 같은 뜻으로 취급하지 않습니다.
4. IIAC `당일 Odp`와 `상세 DeOdp`를 같은 스키마로 가정하지 않습니다.
5. 시간 문자열 `2400`을 무조건 일반 시각으로 파싱하지 않습니다.
6. `f_id`와 `flight_id`를 혼동하지 않습니다.
7. 승객예고는 "예상치", 입국장 혼잡도는 "실시간성 현황"이라는 의미 차이를 유지합니다.
8. 주차요금과 주차현황은 서로 다른 도메인 모델로 유지합니다.
9. `Coordinate` public DTO의 `(lat, lon)` 순서를 GeoJSON용 `(lon, lat)` 순서와 섞지 않습니다.
10. enum을 추가해도 기존 문자열 비교/직렬화 호환성을 깨지 않습니다.

## 11. 문서 업데이트 규칙

- `README.md`: 사용자용 개요와 예시
- `krairport-api.md`: 공급자/엔드포인트/타입 규칙
- `SKILL.md`: AI 구현 가이드
- `docs/testing.md`: fixture, marker, live test 정책
- `docs/coordinates-and-types.md`: enum/type/좌표/공항 메타데이터 정책
- `docs/repeated-mistakes.md`: 재발 방지 규칙
- `docs/troubleshooting.md`: 운영 중 자주 보는 오류와 해결책
- `AGENTS.md`: 에이전트 작업 라우팅, 모듈 소유권, 검증 기준

문서 작성 규칙:

- 파일 위치 정보는 프로젝트 기준 상대 경로로 작성합니다. 예: `src/krairport/client.py`, `docs/testing.md`
- Python 내부 문서(module/class/function docstring과 설명용 주석)는 한글로 작성합니다.
- provider 원문, 코드 식별자, 명령어, URL은 원문을 유지합니다.

## 12. 출처

확인일: 2026-05-06

- KAC 서비스 목록: https://openapi.airport.co.kr/service
- KAC 실시간 항공운항 상세: https://www.data.go.kr/data/15113771/openapi.do
- KAC 항공기 기종/등록번호: https://www.data.go.kr/data/15144867/openapi.do
- KAC 주차요금: https://www.data.go.kr/data/15038474/openapi.do
- IIAC 상세 여객편: https://www.data.go.kr/data/15112968/openapi.do
- IIAC 당일 여객편(다국어): https://www.data.go.kr/data/15095093/openapi.do
- IIAC 주차 정보: https://www.data.go.kr/data/15095047/openapi.do
- IIAC 입국장현황: https://www.data.go.kr/data/15095061/openapi.do
- IIAC 승객예고: https://www.data.go.kr/data/15095066/openapi.do
- OurAirports data downloads: https://ourairports.com/data/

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

IIAC의 14자리 시각 뒤 정확히 `.000`이 붙는 실제 원문도 같은 초의 KST로 허용한다.
비영 소수부는 정밀도를 버려 승인하지 않고 거부하며, 원문과 과거 날짜는 보존한다.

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

## KAC 주차 현황의 공식 GW 전환

`parking_status()`와 `parking_raw_set(provider="kac")`만 공식 15158681의
`https://apis.data.go.kr/B551178/parking-realtime-status/info`를 GET/XML로 요청한다.
공항별 현황은 `schAirportCode`, `pageNo`, `numOfRows`, `type=xml`을 보내며 전체 raw 집합은
공항 필터 없이 페이지 두 필드와 `type=xml`을 보낸다. `serviceKey`는 기존 HTTP 경계에서 주입한다.
기존 `realtime` 인자는 제거하지 않으며 두 값 모두 이 GW를 사용한다. 다른 서비스는 전환하지 않는다.
신규 `parkingAirportCodeName`, `parkingGetdate`/`parkingGettime`은 이름과 KST 시각으로 보존한다.
기존 `sysGetdate`/`datetm`/`updateTime`이 있으면 그 우선순위를 유지한다.
Catalog consumer 식별자는 그대로이며 서비스·operation·endpoint·활용신청 URL만 실제 GW로 정정한다.
HTTP/본문 인증 실패를 빈 집합으로 숨기지 않고 기존 예외·완결성·페이지 상한을 유지한다.
