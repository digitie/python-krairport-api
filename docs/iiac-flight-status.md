# IIAC 하루 출도착 전체 조회

## 범위

`IiacClient.flight_status(searchday, num_of_rows=1000, max_pages=20, lang="K")`와 통합
`KrairportClient.flight_status(airport_code, searchday)`를 추가했다. 통합 메서드는 `ICN`을 IIAC
`StatusOfPassengerFlightsDeOdp`, 그 외 공항을 기존 `KacClient.flight_status()`(KAC 출도착 GW)로
보낸다. 기존 `departures()`/`arrivals()`/`iiac_raw_items()` 계약은 바꾸지 않는다.

요청은 HTTPS `getPassengerDeparturesDeOdp` → `getPassengerArrivalsDeOdp` 순서이고
`type=json`, `searchday`, `from_time=0000`, `to_time=2400`, `lang`, `inqtimechcd=E`,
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

## 검증 정책

- 성공 header, 정수(또는 숫자 문자열) 페이지 메타데이터, 페이지 번호, 항목 수를 페이지마다 확인한다.
  첫 응답에서 서버가 줄인 페이지 크기는 받아들이지만 조회 중 총건수·크기 변경은 오류다.
- 편명·예정시각 누락, 날짜만 있거나 `HHMM`뿐인 시각, 알 수 없는 `codeshare` 값, 대표 편명 없는 Slave,
  대표 편명이 있는 Master, 응답 안에 없거나 예정시각·노선이 다른 대표 운항편, 방향 내 중복 행,
  객체가 아닌 항목, 페이지 예산 소진은 부분 성공 대신 `KrairportParseError`다. 오류 메시지에 행 값을 넣지 않는다.
- 공동운항은 행을 병합하지 않는다. `codeshare`는 행의 역할(Slave = 판매편 `True`, Master = 운항편
  `False`)이고 `master_flight_id`가 대표 운항편이다. 마커로 묶는 것은 소비자의 표시 정책이다.
- 인천 쪽 공항은 코드 `ICN`만 채우고 이름은 만들지 않는다. 상대 공항 코드·이름은 원문 그대로다.
- `remark`는 `lang=K`면 `status_korean`, `lang=E`면 `status_english`다.
