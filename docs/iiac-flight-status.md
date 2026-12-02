# IIAC 하루 출도착 전체 조회

## 범위

`IiacClient.flight_status(searchday, num_of_rows=1000, max_pages=20, lang="K", strict=False)`·
`flight_status_report()`와 통합 `KrairportClient.flight_status(_report)(airport_code, searchday)`를 추가했다. 통합 메서드는 `ICN`을 IIAC
`StatusOfPassengerFlightsDeOdp`, 그 외 공항을 기존 `KacClient.flight_status()`(KAC 출도착 GW)로
보낸다. 기존 `departures()`/`arrivals()`/`iiac_raw_items()` 계약은 바꾸지 않는다.

요청은 HTTPS `getPassengerDeparturesDeOdp` → `getPassengerArrivalsDeOdp` 순서이고
`type=json`, `searchday`, `from_time=0000`, `to_time=2400`, `lang`, `inqtimechcd=S`,
`pageNo`, `numOfRows`를 보낸다. 평문 http는 data.go.kr에서 응답이 멈추므로 쓰지 않는다.

## 실제 응답 근거 (2026-12-02)

로컬 키로 인천 2026-12-02 하루를 `numOfRows=1000` 4회 GET으로 읽었다(재시도·redirect 없음).

| 방향 | totalCount | 1쪽 | 2쪽 | Master | Slave |
|---|---:|---:|---:|---:|---:|
| 출발 | 1179 | 1000 | 179 | 544 | 635 |
| 도착 | 1166 | 1000 | 166 | 535 | 631 |

- `pageNo`·`numOfRows`·`totalCount`는 JSON 정수, `items`는 목록이다.
- 모든 행에 `codeshare`(`Master`/`Slave`)와 `masterflightid`가 있다. Master는 `masterflightid`가
  비어 있고(""/null), Slave는 항상 채워져 있다. Slave마다 같은 방향·같은 `scheduleDateTime`·같은
  `airportCode`의 Master가 응답 안에 있었다(두 페이지를 합쳐 0건 불일치).
- KAC와 달리 판매편마다 `fid`가 다르다. 방향별 `(fid, flightId)`·`(flightId, scheduleDateTime)` 중복은 없다.
- `scheduleDateTime`/`estimatedDateTime`은 12자리 KST 문자열이다. `remark`는 null일 수 있고
  (출발 52·도착 115행), `airline`도 드물게 null이다. `typeOfFlight`는 `I`/`D`다.
- `airport`/`airportCode`는 상대 공항(출발이면 목적지, 도착이면 출발지)이다.

`tests/fixtures/iiac_icn_flights_20261202.json`은 위 응답의 행을 바꾸지 않은 부분 집합(출발 22·도착
15행)이다. 공동운항 묶음 전체, 지연·null remark·null airline·`D` 행을 포함하고 키·URL·헤더는 없다.
원 페이지 SHA256과 totalCount를 `recorded`에 적었다. 부분 집합이므로 하루 전체의 증거로 쓰지 않는다.

## 조회 기준: `inqtimechcd=S`

같은 날(2026-12-02) S·E를 각각 두 페이지씩 읽어 비교했다(GET 8회).

- 두 모드 모두 `searchday`는 **예정** 날짜로 거른다(모든 행의 `scheduleDateTime`이 조회일).
  `inqtimechcd`는 `from_time`/`to_time` 창을 예정시각(S)과 변경시각(E) 중 무엇에 걸지만 바꾼다.
- E는 변경시각이 조회일 밖으로 나간 운항을 뺀다: 00:05 예정이 전날 23:52에 떠난 출발 3편(OM308 등)이
  E에서 빠졌다. 자정을 넘겨 지연된 운항도 같은 이유로 빠지며, 다음 날 조회는 예정 날짜로 거르므로
  어느 날에도 나오지 않는다. 같은 E 조회의 출발 총건수도 약 2시간 사이 1179 → 1176으로 움직였다.
- 행 순서는 두 모드가 같다(같은 서버 순서, 예정·변경시각 어느 쪽으로도 정렬돼 있지 않다). 순서 안정성의
  차이는 없지만, S는 거르는 기준(예정시각)이 하루 중 바뀌지 않아 페이지 사이 총건수가 덜 움직인다.
- 소비자가 쓰는 "변경시각"은 행의 `estimatedDateTime`(→ `estimated_at`)에 그대로 있다. 그래서 S로
  잃는 의미가 없고, 조회일에 예정된 운항 전체를 얻는다. KAC GW의 `searchday`(예정 날짜)와도 같다.

## 검증 정책

- **봉투·페이지 이탈은 실패**(`KrairportParseError`): 성공 header, 정수(또는 숫자 문자열) 페이지
  메타데이터, 페이지 번호, 항목 수. 첫 페이지의 `totalCount`로 이 방향에 필요한 페이지 수를 계산해
  남은 예산(`max_pages`, 두 방향 합산)보다 많으면 더 부르지 않고 실패한다.
- **조회 중 변경**: 총건수·크기가 바뀌거나 방향 안에 같은 `(fid, flightId)`가 다시 보이면 그 방향을
  처음부터 한 번 다시 읽는다(`rereads`). 다시 읽어도 바뀌면 실패다. 다시 읽기도 예산을 쓴다.
- **행 하나의 이탈은 그 행만 버린다**(`dropped_rows`에 사유별로 센다): 객체가 아닌 항목, 편명·예정시각
  없음, 날짜만 있거나 해석할 수 없는 예정시각. 시각은 조회일을 기준 날짜로 해석하므로 `HHMM`과
  `2400`(·`…2400`, 다음 날 00:00)은 정상이다. 해석할 수 없는 변경시각, 알 수 없는 `codeshare` 값,
  자기 편명이 아닌 `masterflightid`를 가진 운항편은 행을 남기고 그 값만 비운다(`flagged_rows`).
- **대표 운항편이 없는 판매편**(대표 편명 없음·자기 자신, 응답 안에 없음, 예정시각·노선이 다름 — 다른 방향,
  자정을 넘긴 운항, 경유지가 다른 노선 등)은 자기 행으로 두고 `master_flight_id`를 비운다(`orphan_codeshares`).
  `codeshare` 필드가 없는 운항편도 판매편의 대표가 될 수 있다. 운항편이 `masterflightid == flightId`면 받아들인다.
- 집계가 하나라도 있으면 `krairport.providers.iiac` logger에 WARNING 한 줄(사유와 수만, 행 값 없음)을 남긴다.
  `flight_status_report()`가 집계를, `flight_status()`가 `flights`만 돌려준다.
- `strict=True`(기본 꺼짐)면 행 이탈과 대표 없는 판매편도 실패다.
- 공동운항은 행을 병합하지 않는다. `codeshare`는 행의 역할(Slave = 판매편 `True`, Master = 운항편
  `False`)이고 `master_flight_id`가 대표 운항편이다. 마커로 묶는 것은 소비자의 표시 정책이다.
- 인천 쪽 공항은 코드 `ICN`만 채우고 이름은 만들지 않는다. 상대 공항 코드·이름은 원문 그대로다.
- `remark`는 `lang=K`면 `status_korean`, `lang=E`면 `status_english`다.

## schema drift guard(#17)와의 연결

#17(`3d4a961`) 위로 다시 올렸다. `_read_status_direction`이 페이지마다 객체 행에
`check_schema_drift(rows, fields.IIAC_FLIGHT_STATUS, self._schema_drift)`를 건다.

- `IIAC_FLIGHT_STATUS`(`providers/_source_fields.py`)는 이 메서드의 파서 `_build_status_flight`가 읽는 키 표다.
  위 실응답 4페이지에서 모든 행에 있던 `flightId`·`fid`·`scheduleDateTime`·`estimatedDateTime`·`airline`·
  `codeshare`·`masterflightid`·`remark`·`terminalid`·`gatenumber`·`typeOfFlight`를 **검증** 필드로 둔다
  (null 값은 키가 있는 것으로 본다). `airport`·`airportCode`와 파서가 읽지 않는 `chkinrange`·`fstandposition`·
  `carousel`·`exitnumber`는 `known_keys`다.
- 키가 한 페이지의 **모든** 행에서 사라지면 행 이탈(그 행만 버림)이 아니라 형식 변경이다:
  `schema_drift="raise"`(기본)면 `KrairportSchemaDriftError`(`KrairportParseError` 하위)로 하루 전체가 실패하고,
  `"warn"`이면 경고만 내고 계속한다. 키 이름이 바뀌어 모든 행이 "편명 없음"으로 조용히 버려지는 일을 막는다.
- 한 페이지 단위 `departures()`/`arrivals()`의 표 `IIAC_FLIGHT`(`_build_flight`)는 #17 그대로 미검증이다 — 그 파서의
  alias 묶음이 DeOdp 실제 키와 다르고, 당일 Odp는 실응답을 보지 못했다.

## 실측 수용

`tests/test_live.py::test_live_iiac_flight_status_reads_a_whole_day`(`-m live_iiac`, 기본 제외, GET 약 4회)를
2026-12-02에 한 번 돌려 통과했다(버린 행·대표 없는 판매편·다시 읽기 0).
