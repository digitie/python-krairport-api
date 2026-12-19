"""인천국제공항공사(IIAC) 공급자 어댑터."""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from krairport._convert import (
    as_list,
    first_value,
    strip_or_none,
    to_bool_or_none,
    to_float_or_none,
    to_int_or_none,
)
from krairport._drift import (
    SchemaDriftMode,
    SourceFields,
    check_schema_drift,
    validate_schema_drift_mode,
)
from krairport._http import DEFAULT_MAX_RETRY_AFTER, HttpClient, SessionLike
from krairport._parking_pages import collect_parking_pages
from krairport._ratelimit import AsyncTokenBucket
from krairport._routing import ensure_iiac_airport
from krairport._time import parse_kst_datetime
from krairport.enums import Direction, Provider, normalize_direction
from krairport.exceptions import KrairportParseError
from krairport.geo import Coordinate, address_from_mapping
from krairport.models import (
    AirportFacility,
    ArrivalCongestion,
    BusRoute,
    Flight,
    FlightSchedule,
    FlightStatusReport,
    IiacParkingFee,
    ParkingAreaStatus,
    ParkingRawSet,
    PassengerForecast,
    ServiceDestination,
    TaxiStatus,
    WorldWeather,
)
from krairport.providers import _source_fields as fields

DETAILED_FLIGHTS_BASE = "https://apis.data.go.kr/B551177/StatusOfPassengerFlightsDeOdp"
TODAY_FLIGHTS_BASE = "https://apis.data.go.kr/B551177/StatusOfPassengerFlightsOdp"
PARKING_BASE = "https://apis.data.go.kr/B551177/StatusOfParking"
ARRIVAL_CONGESTION_BASE = "https://apis.data.go.kr/B551177/StatusOfArrivals"
PASSENGER_FORECAST_BASE = "https://apis.data.go.kr/B551177/PassengerNoticeKR"
TAXI_BASE = "https://apis.data.go.kr/B551177/StatusOfTaxi"
BUS_BASE = "https://apis.data.go.kr/B551177/BusInformation"
WEATHER_BASE = "https://apis.data.go.kr/B551177/StatusOfPassengerWorldWeatherInfo"
PAX_SCHEDULE_BASE = "https://apis.data.go.kr/B551177/PaxFltSched"
DESTINATION_BASE = "https://apis.data.go.kr/B551177/StatusOfSrvDestinations"
FACILITY_BASE = "https://apis.data.go.kr/B551177/StatusOfFacility"
PARKING_FEE_BASE = "https://apis.data.go.kr/B551177/ParkingChargeInfo"
_SAFE_PATH_PART = re.compile(r"^[A-Za-z0-9_]+$")
logger = logging.getLogger(__name__)
_STATUS_LANGS = frozenset({"K", "E"})
#: DeOdp `codeshare`는 행의 역할이다: Master = 운항편, Slave = 공동운항 판매편.
_CODESHARE_ROLES = {"MASTER": False, "SLAVE": True}




class IiacClient:
    """인천국제공항공사 비동기 API 클라이언트."""

    def __init__(
        self,
        service_key: str | None,
        *,
        session: SessionLike | None = None,
        timeout: float = 10.0,
        retries: int = 3,
        max_rps: float = 5.0,
        rate_limiter: AsyncTokenBucket | None = None,
        max_retry_after: float = DEFAULT_MAX_RETRY_AFTER,
        schema_drift: SchemaDriftMode = "raise",
    ) -> None:
        self._schema_drift = validate_schema_drift_mode(schema_drift)
        self._http = HttpClient(
            service_key,
            session=session,
            timeout=timeout,
            retries=retries,
            max_rps=max_rps,
            rate_limiter=rate_limiter,
            max_retry_after=max_retry_after,
        )

    async def __aenter__(self) -> IiacClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    def _rows(self, data: Mapping[str, Any], spec: SourceFields) -> list[dict[str, Any]]:
        return self._checked(_extract_items(data), spec)

    def _checked(
        self, rows: list[dict[str, Any]], spec: SourceFields,
    ) -> list[dict[str, Any]]:
        check_schema_drift(rows, spec, self._schema_drift)
        return rows

    async def departures(
        self,
        *,
        airport_code: str = "ICN",
        searchday: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        flight_id: str | None = None,
        flight_unique_id: str | None = None,
        airline_code: str | None = None,
        counterpart_airport_code: str | None = None,
        lang: str = "K",
        inqtimechcd: str = "E",
        detailed: bool = True,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> list[Flight]:
        ensure_iiac_airport(airport_code)
        base = DETAILED_FLIGHTS_BASE if detailed else TODAY_FLIGHTS_BASE
        operation = "getPassengerDeparturesDeOdp" if detailed else "getPassengerDeparturesOdp"
        params = {
            "type": "json",
            "searchday": searchday if detailed else None,
            "from_time": from_time,
            "to_time": to_time,
            "airport_code": counterpart_airport_code,
            "f_id": flight_unique_id,
            "flight_id": flight_id,
            "airline": airline_code,
            "lang": lang,
            "inqtimechcd": inqtimechcd,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(f"{base}/{operation}", params)
        rows = self._rows(data, fields.IIAC_FLIGHT)
        return [_build_flight(row, direction=Direction.DEPARTURE, lang=lang) for row in rows]

    async def arrivals(
        self,
        *,
        airport_code: str = "ICN",
        searchday: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        flight_id: str | None = None,
        flight_unique_id: str | None = None,
        airline_code: str | None = None,
        counterpart_airport_code: str | None = None,
        lang: str = "K",
        inqtimechcd: str = "E",
        detailed: bool = True,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> list[Flight]:
        ensure_iiac_airport(airport_code)
        base = DETAILED_FLIGHTS_BASE if detailed else TODAY_FLIGHTS_BASE
        operation = "getPassengerArrivalsDeOdp" if detailed else "getPassengerArrivalsOdp"
        params = {
            "type": "json",
            "searchday": searchday if detailed else None,
            "from_time": from_time,
            "to_time": to_time,
            "airport_code": counterpart_airport_code,
            "f_id": flight_unique_id,
            "flight_id": flight_id,
            "airline": airline_code,
            "lang": lang,
            "inqtimechcd": inqtimechcd,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(f"{base}/{operation}", params)
        rows = self._rows(data, fields.IIAC_FLIGHT)
        return [_build_flight(row, direction=Direction.ARRIVAL, lang=lang) for row in rows]

    async def flight_status(
        self,
        *,
        searchday: str,
        airport_code: str = "ICN",
        num_of_rows: int = 1000,
        max_pages: int = 20,
        lang: str = "K",
        strict: bool = False,
    ) -> list[Flight]:
        """`flight_status_report()`의 `flights`만 돌려준다."""
        report = await self.flight_status_report(
            searchday=searchday, airport_code=airport_code, num_of_rows=num_of_rows,
            max_pages=max_pages, lang=lang, strict=strict,
        )
        return report.flights

    async def flight_status_report(
        self,
        *,
        searchday: str,
        airport_code: str = "ICN",
        num_of_rows: int = 1000,
        max_pages: int = 20,
        lang: str = "K",
        strict: bool = False,
    ) -> FlightStatusReport:
        """조회일(KST) 인천 여객편 출발·도착 전체를 끝까지 읽는다.

        `StatusOfPassengerFlightsDeOdp`를 0000~2400·예정시각 기준(`inqtimechcd=S`)으로 부른다.
        봉투·페이지 이탈(header·메타데이터·항목 수·예산)은 실패다. 조회 중 총건수·크기가 바뀌거나
        방향 안에 중복 행이 보이면 그 방향을 한 번 다시 읽고, 또 바뀌면 실패한다.
        행 하나의 이탈(편명·예정시각 없음, 해석할 수 없는 시각 등)은 그 행만 버리고 사유별로 센다.
        대표 운항편을 찾을 수 없는 판매편은 자기 행으로 두고 `master_flight_id`를 비운다.
        `strict=True`면 행 이탈과 그런 판매편도 실패로 본다.
        """
        ensure_iiac_airport(airport_code)
        if not re.fullmatch(r"[0-9]{8}", searchday):
            raise ValueError("searchday는 YYYYMMDD 형식이어야 합니다.")
        datetime.strptime(searchday, "%Y%m%d")
        if type(num_of_rows) is not int or not 1 <= num_of_rows <= 1000:
            raise ValueError("num_of_rows는 1~1000 정수여야 합니다.")
        if type(max_pages) is not int or not 2 <= max_pages <= 100:
            raise ValueError("max_pages는 2~100 정수여야 합니다.")
        if lang not in _STATUS_LANGS:
            raise ValueError("lang은 K 또는 E여야 합니다.")
        budget = _PageBudget(max_pages)
        flights: list[Flight] = []
        dropped: Counter[str] = Counter()
        flagged: Counter[str] = Counter()
        orphans = rereads = 0
        for direction, operation in (
            (Direction.DEPARTURE, "getPassengerDeparturesDeOdp"),
            (Direction.ARRIVAL, "getPassengerArrivalsDeOdp"),
        ):
            for attempt in (0, 1):
                try:
                    read = await self._read_status_direction(
                        operation, direction, searchday=searchday, lang=lang,
                        num_of_rows=num_of_rows, budget=budget,
                    )
                    break
                except _PageShift:
                    if attempt:
                        raise KrairportParseError(
                            "IIAC 출도착 페이지가 조회 중 바뀌었습니다(다시 읽어도 같음)."
                        ) from None
                    rereads += 1
            rows, row_dropped, row_flagged = read
            resolved, orphan_count = _resolve_codeshare_masters(rows)
            if strict and (row_dropped or orphan_count):
                raise KrairportParseError(
                    "IIAC 출도착 행 이탈 또는 대표 운항편 없는 판매편이 있습니다."
                )
            dropped.update(row_dropped)
            flagged.update(row_flagged)
            orphans += orphan_count
            flights.extend(resolved)
        report = FlightStatusReport(
            flights=flights, dropped_rows=dict(dropped), flagged_rows=dict(flagged),
            orphan_codeshares=orphans, rereads=rereads,
        )
        if dropped or flagged or orphans or rereads:
            logger.warning(
                "IIAC 출도착 %s: 버린 행 %s, 표시한 행 %s, 대표 없는 판매편 %d, 다시 읽기 %d",
                searchday, dict(dropped), dict(flagged), orphans, rereads,
            )
        return report

    async def _read_status_direction(
        self,
        operation: str,
        direction: Direction,
        *,
        searchday: str,
        lang: str,
        num_of_rows: int,
        budget: _PageBudget,
    ) -> tuple[list[Flight], Counter[str], Counter[str]]:
        page_no = 1
        expected: tuple[int, int] | None = None
        identities: set[tuple[str, ...]] = set()
        rows: list[Flight] = []
        dropped: Counter[str] = Counter()
        flagged: Counter[str] = Counter()
        while True:
            budget.spend()
            data = await self._http.get_json(f"{DETAILED_FLIGHTS_BASE}/{operation}", {
                "type": "json", "searchday": searchday, "from_time": "0000",
                "to_time": "2400", "lang": lang, "inqtimechcd": "S",
                "pageNo": page_no, "numOfRows": num_of_rows,
            })
            candidates, total, size = _flight_status_page(data, page_no)
            # 키가 페이지 전체에서 사라지면 형식 변경이다(행 이탈과 달리 하루 전체를 실패로 본다).
            check_schema_drift(
                [row for row in candidates if isinstance(row, Mapping)],
                fields.IIAC_FLIGHT_STATUS, self._schema_drift,
            )
            if expected is None:
                # 첫 페이지 총건수로 이 방향의 남은 페이지를 안다. 모자라면 부르지 않고 실패.
                budget.require(-(-total // size) - 1)
            elif (total, size) != expected:
                raise _PageShift
            expected = (total, size)
            for row in candidates:
                flight, issue = _build_status_flight(
                    row, direction=direction, lang=lang, searchday=searchday,
                )
                if flight is None:
                    dropped[issue or "invalid_row"] += 1
                    continue
                if issue:
                    flagged[issue] += 1
                identity = (
                    ("fid", flight.flight_unique_id, flight.flight_id)
                    if flight.flight_unique_id
                    else ("schedule", flight.flight_id, str(flight.scheduled_at))
                )
                if identity in identities:
                    raise _PageShift
                identities.add(identity)
                rows.append(flight)
            if page_no * size >= total:
                return rows, dropped, flagged
            page_no += 1

    async def parking_status(
        self,
        *,
        airport_code: str = "ICN",
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[ParkingAreaStatus]:
        ensure_iiac_airport(airport_code)
        params = {"type": "json", "pageNo": page_no, "numOfRows": num_of_rows}
        data = await self._http.get_json(f"{PARKING_BASE}/getTrackingParking", params)
        rows = self._rows(data, fields.IIAC_PARKING_STATUS)
        return [_build_parking_status(row) for row in rows]

    async def arrival_congestion(
        self,
        *,
        airport_code: str = "ICN",
        terminal: str | None = None,
        airport: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[ArrivalCongestion]:
        ensure_iiac_airport(airport_code)
        params = {
            "type": "json",
            "terno": terminal,
            "airport": airport,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(f"{ARRIVAL_CONGESTION_BASE}/getArrivalsCongestion", params)
        return [
            _build_arrival_congestion(row, terminal_hint=terminal)
            for row in self._rows(data, fields.IIAC_ARRIVAL_CONGESTION)
        ]

    async def passenger_forecast(
        self,
        *,
        airport_code: str = "ICN",
        selectdate: int = 0,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[PassengerForecast]:
        ensure_iiac_airport(airport_code)
        params = {
            "type": "json",
            "selectdate": str(selectdate),
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(
            f"{PASSENGER_FORECAST_BASE}/getfPassengerNoticeIKR",
            params,
        )
        rows = self._rows(data, fields.IIAC_PASSENGER_FORECAST)
        return [_build_passenger_forecast(row) for row in rows]

    async def taxi_status(
        self,
        *,
        airport_code: str = "ICN",
        terminal: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[TaxiStatus]:
        ensure_iiac_airport(airport_code)
        params = {
            "type": "json",
            "terno": terminal,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(f"{TAXI_BASE}/getTaxiStatus", params)
        rows = self._rows(data, fields.IIAC_TAXI)
        return [_build_taxi_status(row, terminal_hint=terminal) for row in rows]

    async def bus_routes(
        self,
        *,
        airport_code: str = "ICN",
        area: str = "1",
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[BusRoute]:
        ensure_iiac_airport(airport_code)
        params = {"type": "json", "area": area, "pageNo": page_no, "numOfRows": num_of_rows}
        data = await self._http.get_json(f"{BUS_BASE}/getBusInfo", params)
        return [_build_bus_route(row) for row in self._rows(data, fields.IIAC_BUS)]

    async def world_weather(
        self,
        *,
        direction: str | Direction,
        airport_code: str = "ICN",
        from_time: str | None = None,
        to_time: str | None = None,
        airport: str | None = None,
        flight_id: str | None = None,
        airline_code: str | None = None,
        lang: str = "K",
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[WorldWeather]:
        ensure_iiac_airport(airport_code)
        direction_value = normalize_direction(direction)
        if direction_value is Direction.ARRIVAL:
            operation = "getPassengerArrivalsWorldWeather"
        elif direction_value is Direction.DEPARTURE:
            operation = "getPassengerDeparturesWorldWeather"
        params = {
            "type": "json",
            "from_time": from_time,
            "to_time": to_time,
            "airport": airport,
            "flight_id": flight_id,
            "airline": airline_code,
            "lang": lang,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(f"{WEATHER_BASE}/{operation}", params)
        return [
            _build_world_weather(row, direction=direction_value)
            for row in self._rows(data, fields.IIAC_WORLD_WEATHER)
        ]

    async def flight_schedules(
        self,
        *,
        direction: str | Direction,
        airport_code: str = "ICN",
        counterpart_airport_code: str | None = None,
        airline_code: str | None = None,
        flight_id: str | None = None,
        lang: str = "K",
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[FlightSchedule]:
        ensure_iiac_airport(airport_code)
        direction_value = normalize_direction(direction)
        if direction_value is Direction.ARRIVAL:
            operation = "getPaxFltSchedArrivals"
        elif direction_value is Direction.DEPARTURE:
            operation = "getPaxFltSchedDepartures"
        params = {
            "type": "json",
            "airport_code": counterpart_airport_code,
            "airline": airline_code,
            "flight_id": flight_id,
            "lang": lang,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(f"{PAX_SCHEDULE_BASE}/{operation}", params)
        return [
            _build_flight_schedule(row, direction=direction_value)
            for row in self._rows(data, fields.IIAC_FLIGHT_SCHEDULE)
        ]

    async def service_destinations(
        self,
        *,
        airport_code: str | None = None,
        lang: str = "K",
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[ServiceDestination]:
        params = {
            "type": "json",
            "airport_code": airport_code,
            "lang": lang,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(f"{DESTINATION_BASE}/getServiceDestinationInfo", params)
        rows = self._rows(data, fields.IIAC_SERVICE_DESTINATION)
        return [_build_service_destination(row) for row in rows]

    async def facilities(
        self,
        *,
        airport_code: str = "ICN",
        facility_name: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[AirportFacility]:
        ensure_iiac_airport(airport_code)
        params = {
            "type": "json",
            "facility_nm": facility_name,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_json(f"{FACILITY_BASE}/getFacilityKR", params)
        return [_build_facility(row) for row in self._rows(data, fields.IIAC_FACILITY)]

    async def parking_raw_set(
        self, *, page_size: int = 100, max_pages: int = 10,
    ) -> ParkingRawSet:
        """원천 total·페이지 수신이 일치하는 전체 주차장 원시 집합을 반환한다."""

        async def fetch(page: int, size: int) -> Mapping[str, Any]:
            return await self._http.get_json(
                f"{PARKING_BASE}/getTrackingParking",
                {"type": "json", "pageNo": page, "numOfRows": size},
            )

        return await collect_parking_pages(
            fetch, _extract_items, provider=Provider.IIAC, page_size=page_size, max_pages=max_pages,
        )

    async def parking_fee_raw_set(
        self, *, page_size: int = 100, max_pages: int = 5,
    ) -> ParkingRawSet:
        """주차요금 설명(`ParkingChargeInfo`) 전체를 주차 현황과 같은 완결성 검증으로 받는다.

        원시 집합이지만 형식 변경 감지(`IIAC_PARKING_FEE`, 실응답 검증)를 건다.
        소비자가 이 집합을 `parse_iiac_parking_fees`에 넘기므로 키가 사라진 응답을
        여기서 먼저 `KrairportSchemaDriftError`로 막는다.
        """
        from krairport.providers._source_fields import IIAC_PARKING_FEE

        async def fetch(page: int, size: int) -> Mapping[str, Any]:
            return await self._http.get_json(
                f"{PARKING_FEE_BASE}/getParkingChargeInformation",
                {"type": "json", "pageNo": page, "numOfRows": size},
            )

        receipt = await collect_parking_pages(
            fetch, _extract_items, provider=Provider.IIAC, page_size=page_size, max_pages=max_pages,
        )
        self._checked(list(receipt.items), IIAC_PARKING_FEE)
        return receipt

    async def parking_fees(self) -> list[IiacParkingFee]:
        """주차요금 설명을 엄격히 해석한 요금표. 해석 규칙은 `parse_iiac_parking_fees`와 같다."""
        from krairport.parking import parse_iiac_parking_fees
        from krairport.providers._source_fields import IIAC_PARKING_FEE

        rows = list((await self.parking_fee_raw_set()).items)
        return parse_iiac_parking_fees(self._checked(rows, IIAC_PARKING_FEE))

    async def raw_items(
        self,
        service: str,
        operation: str,
        params: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """B551177 인천공항 서비스의 JSON 원시 항목을 정규화해 반환한다."""

        _validate_path_part(service)
        _validate_path_part(operation)
        request_params = {"type": "json"} | dict(params or {})
        data = await self._http.get_json(
            f"https://apis.data.go.kr/B551177/{service}/{operation}",
            request_params,
        )
        return _extract_items(data)


def _extract_items(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    response = data.get("response", data)
    if not isinstance(response, Mapping):
        raise KrairportParseError("JSON response does not contain a response object")
    body = response.get("body", response)
    if not isinstance(body, Mapping):
        return []
    items = body.get("items")
    if items is None or (isinstance(items, str) and not items.strip()):
        return []
    if isinstance(items, Mapping):
        inner = items.get("item")
        if inner is None or (isinstance(inner, str) and not inner.strip()):
            return []
        candidates = as_list(inner)
    else:
        candidates = as_list(items)

    rows: list[dict[str, Any]] = []
    for item in candidates:
        if not isinstance(item, dict):
            raise KrairportParseError("JSON item is not an object")
        rows.append(item)
    return rows


def _parse_codeshare(value: Any) -> bool | None:
    text = strip_or_none(value)
    if text is None:
        return None
    role = _CODESHARE_ROLES.get(text.upper())
    if role is not None:
        return role
    return to_bool_or_none(text)


def _build_flight(row: Mapping[str, Any], *, direction: Direction, lang: str = "K") -> Flight:
    try:
        flight_id = str(first_value(row, "flightId", "flight_id", "airFln", "airfln") or "")
        departing = direction is Direction.DEPARTURE
        counterpart_code = strip_or_none(first_value(row, "airportCode"))
        counterpart_name = strip_or_none(first_value(row, "airport"))
        explicit_dep_code = strip_or_none(
            first_value(row, "departureAirportCode", "depAirportCode")
        )
        explicit_arr_code = strip_or_none(
            first_value(row, "arrivedKor", "arrAirportCode", "destinationAirportCode")
        )
        dep_code = explicit_dep_code or (
            "ICN" if departing else (counterpart_code or counterpart_name)
        )
        arr_code = explicit_arr_code or (
            (counterpart_code or counterpart_name) if departing else "ICN"
        )
        remark = strip_or_none(row.get("remark"))
        lang_upper = lang.upper()
        return Flight(
            provider=Provider.IIAC,
            airport_code="ICN",
            flight_id=flight_id,
            flight_unique_id=strip_or_none(first_value(row, "f_id", "fid", "ufid")),
            direction=direction,
            airline_name=strip_or_none(
                first_value(row, "airline", "airlineKorean", "airlineEnglish", "airlineNm")
            ),
            airline_code=strip_or_none(first_value(row, "airlineCode")),
            departure_airport_code=dep_code,
            arrival_airport_code=arr_code,
            departure_airport_name=None if departing else counterpart_name,
            arrival_airport_name=counterpart_name if departing else None,
            scheduled_at=parse_kst_datetime(
                first_value(row, "scheduleDateTime", "scheduledatetime", "scheduletime")
            ),
            estimated_at=parse_kst_datetime(
                first_value(row, "estimatedDateTime", "estimateddatetime", "estimatedtime")
            ),
            status_korean=strip_or_none(first_value(row, "remarkKor", "rmkKor", "statusKor"))
            or (remark if lang_upper == "K" else None),
            status_english=strip_or_none(first_value(row, "remarkEng", "rmkEng", "statusEng"))
            or (remark if lang_upper == "E" else None),
            terminal=strip_or_none(first_value(row, "terminalid", "terminalId", "terminal")),
            gate=strip_or_none(first_value(row, "gatenumber", "gateNumber", "gate")),
            codeshare=_parse_codeshare(first_value(row, "codeshare", "cdsrYn")),
            master_flight_id=strip_or_none(row.get("masterflightid")),
            line_type=strip_or_none(row.get("typeOfFlight")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC flight record: {exc}") from exc


class _PageShift(Exception):
    """조회 중 페이지 범위가 바뀌었거나 방향 안에 중복 행이 보였다(그 방향을 다시 읽는다)."""


class _PageBudget:
    """출발·도착을 합한 논리 페이지 상한."""

    def __init__(self, max_pages: int) -> None:
        self.remaining = max_pages

    def spend(self) -> None:
        if self.remaining <= 0:
            raise KrairportParseError("IIAC 출도착 페이지 예산 소진: 불완전한 결과")
        self.remaining -= 1

    def require(self, pages: int) -> None:
        if pages > self.remaining:
            raise KrairportParseError("IIAC 출도착 페이지 예산이 총건수에 모자랍니다(불완전)")


def _flight_status_page(
    data: Mapping[str, Any], page_no: int,
) -> tuple[list[Any], int, int]:
    """전체 조회 한 페이지: 성공 header·정수 페이지 메타데이터·항목 수를 모두 확인한다."""
    response = data.get("response")
    if not isinstance(response, Mapping):
        raise KrairportParseError("IIAC 출도착 응답에 response가 없습니다.")
    header = response.get("header")
    if not isinstance(header, Mapping) or str(header.get("resultCode", "")).strip() not in {
        "00", "0",
    }:
        raise KrairportParseError("IIAC 출도착 성공 상태가 없습니다.")
    body = response.get("body")
    if not isinstance(body, Mapping):
        raise KrairportParseError("IIAC 출도착 페이지 body가 없습니다.")
    numbers = []
    for field in ("pageNo", "numOfRows", "totalCount"):
        value = body.get(field)
        if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,10}", str(value)):
            raise KrairportParseError("IIAC 출도착 페이지 메타데이터가 올바르지 않습니다.")
        numbers.append(int(str(value)))
    page, size, total = numbers
    if page != page_no or size < 1 or (total == 0 and page != 1):
        raise KrairportParseError("IIAC 출도착 페이지 범위가 올바르지 않습니다.")
    items: Any = body.get("items")
    if isinstance(items, Mapping):
        items = items.get("item")
    if items is None or items == "":
        candidates: list[Any] = []
    elif isinstance(items, list):
        candidates = items
    elif isinstance(items, Mapping):
        candidates = [items]
    else:
        raise KrairportParseError("IIAC 출도착 페이지 항목 구조가 올바르지 않습니다.")
    if len(candidates) != max(0, min(size, total - (page - 1) * size)):
        raise KrairportParseError("IIAC 출도착 페이지 항목 수가 맞지 않습니다.")
    return candidates, total, size


def _status_time(value: Any, searchday: str) -> datetime | None:
    """12/14자리 KST, 조회일 기준 `HHMM`. `2400`(또는 `…2400`)은 다음 날 00:00이다."""
    text = strip_or_none(value)
    if text is None:
        return None
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) == 12 and digits.endswith("2400"):
        return parse_kst_datetime("2400", base_date=digits[:8])
    return parse_kst_datetime(text, base_date=searchday, require_time=True)


def _build_status_flight(
    row: Any, *, direction: Direction, lang: str, searchday: str,
) -> tuple[Flight | None, str | None]:
    """DeOdp 한 행 → (Flight 또는 버림, 사유). `airport`/`airportCode`는 상대 공항이다."""
    if not isinstance(row, Mapping):
        return None, "not_object"
    flight_id = strip_or_none(row.get("flightId"))
    if flight_id is None:
        return None, "missing_flight_id"
    if strip_or_none(row.get("scheduleDateTime")) is None:
        return None, "missing_schedule"
    try:
        scheduled = _status_time(row.get("scheduleDateTime"), searchday)
    except (TypeError, ValueError):
        return None, "bad_schedule"
    issue: str | None = None
    try:
        estimated = _status_time(row.get("estimatedDateTime"), searchday)
    except (TypeError, ValueError):
        estimated, issue = None, "bad_estimated"
    role = strip_or_none(row.get("codeshare"))
    codeshare = None if role is None else _CODESHARE_ROLES.get(role.upper())
    master = strip_or_none(row.get("masterflightid"))
    if role is not None and codeshare is None:
        # 역할을 모르면 관계도 믿지 않는다: 자기 행으로 둔다.
        master, issue = None, "unknown_codeshare"
    elif codeshare is not True and master is not None and master != flight_id:
        master, issue = None, "master_id_on_operating_row"
    counterpart_code = strip_or_none(row.get("airportCode"))
    counterpart_name = strip_or_none(row.get("airport"))
    departing = direction is Direction.DEPARTURE
    remark = strip_or_none(row.get("remark"))
    try:
        flight = Flight(
            provider=Provider.IIAC,
            airport_code="ICN",
            flight_id=flight_id,
            flight_unique_id=strip_or_none(row.get("fid")),
            direction=direction,
            airline_name=strip_or_none(row.get("airline")),
            airline_code=None,
            departure_airport_code="ICN" if departing else counterpart_code,
            arrival_airport_code=counterpart_code if departing else "ICN",
            departure_airport_name=None if departing else counterpart_name,
            arrival_airport_name=counterpart_name if departing else None,
            scheduled_at=scheduled,
            estimated_at=estimated,
            status_korean=remark if lang == "K" else None,
            status_english=remark if lang == "E" else None,
            terminal=strip_or_none(row.get("terminalid")),
            gate=strip_or_none(row.get("gatenumber")),
            codeshare=codeshare,
            master_flight_id=master,
            line_type=strip_or_none(row.get("typeOfFlight")),
            raw=dict(row),
        )
    except (TypeError, ValueError):
        return None, "invalid_row"
    return flight, issue


def _resolve_codeshare_masters(flights: list[Flight]) -> tuple[list[Flight], int]:
    """판매편의 대표 운항편이 같은 방향·예정시각·노선으로 응답 안에 없으면 자기 행으로 둔다.

    다른 방향·자정을 넘긴 운항·경유지가 다른 노선·`codeshare` 필드가 없는 운항편 등 원천이
    관계를 끝까지 보여 주지 않는 경우다. 그 판매편은 `master_flight_id`를 비우고 센다.
    """
    masters = {
        (flight.flight_id, flight.scheduled_at): flight
        for flight in flights if flight.codeshare is not True
    }
    resolved: list[Flight] = []
    orphans = 0
    for flight in flights:
        if flight.codeshare is True:
            master = masters.get((flight.master_flight_id or "", flight.scheduled_at))
            if master is None or (
                master.departure_airport_code, master.arrival_airport_code,
            ) != (flight.departure_airport_code, flight.arrival_airport_code):
                orphans += 1
                flight = flight.model_copy(update={"master_flight_id": None})
        resolved.append(flight)
    return resolved, orphans


def _build_parking_status(row: Mapping[str, Any]) -> ParkingAreaStatus:
    try:
        return ParkingAreaStatus(
            airport_code="ICN",
            terminal=strip_or_none(first_value(row, "terminal", "terminalid", "terno")),
            # 실응답(2026-11-13·2026-12-02): floor=주차장 이름, parking=점유, parkingarea=면수.
            parking_area=str(first_value(row, "floor", "parkingArea", "parkingName") or ""),
            occupied=to_int_or_none(
                first_value(row, "parking", "parkingIstay", "occupied", "parkingCount")
            ),
            capacity=to_int_or_none(
                first_value(row, "parkingarea", "parkingFullSpace", "capacity", "totalCount")
            ),
            updated_at=parse_kst_datetime(first_value(row, "datetm", "updatedAt", "sysGetdate")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC parking status record: {exc}") from exc


def _build_arrival_congestion(
    row: Mapping[str, Any], *, terminal_hint: str | None
) -> ArrivalCongestion:
    try:
        return ArrivalCongestion(
            terminal=str(
                first_value(row, "terno", "terminal", "terminalid") or terminal_hint or ""
            ),
            entry_gate=str(first_value(row, "entrygate", "entryGate", "gatearea", "gate") or ""),
            flight_id=strip_or_none(first_value(row, "flightid", "flight_id", "flightId")),
            airport_code=strip_or_none(first_value(row, "airport", "airportcode", "airportCode")),
            gate_number=strip_or_none(first_value(row, "gatenumber", "gateNumber")),
            scheduled_at=parse_kst_datetime(
                first_value(row, "scheduleDateTime", "scheduledatetime", "scheduletime")
            ),
            estimated_at=parse_kst_datetime(
                first_value(row, "estimatedDateTime", "estimateddatetime", "estimatedtime")
            ),
            korean_count=to_int_or_none(first_value(row, "kor", "korean", "koreanCount")),
            foreign_count=to_int_or_none(first_value(row, "foreigner", "foreign", "foreignCount")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC arrival congestion record: {exc}") from exc


def _build_passenger_forecast(row: Mapping[str, Any]) -> PassengerForecast:
    try:
        return PassengerForecast(
            display_date=str(first_value(row, "adate", "displayDate") or ""),
            time_range=str(first_value(row, "atime", "timeRange") or ""),
            t1_arrival_east=to_int_or_none(first_value(row, "t1eg1")),
            t1_arrival_west=to_int_or_none(first_value(row, "t1eg2")),
            t1_departure_total=to_int_or_none(first_value(row, "t1dgsum1")),
            t2_arrival_total=to_int_or_none(first_value(row, "t2egsum1")),
            t2_departure_total=to_int_or_none(first_value(row, "t2dgsum1")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC passenger forecast record: {exc}") from exc


def _build_taxi_status(row: Mapping[str, Any], *, terminal_hint: str | None) -> TaxiStatus:
    try:
        return TaxiStatus(
            provider=Provider.IIAC,
            airport_code="ICN",
            terminal=strip_or_none(first_value(row, "terno", "terminal")) or terminal_hint,
            stand=strip_or_none(first_value(row, "taxistand", "bestVantaxistand", "stand")),
            seoul_count=to_int_or_none(first_value(row, "seoultaxicnt", "seoulCount")),
            incheon_count=to_int_or_none(first_value(row, "incheontaxicnt", "incheonCount")),
            gyeonggi_count=to_int_or_none(first_value(row, "gyenggitaxicnt", "gyeonggiCount")),
            intercity_count=to_int_or_none(first_value(row, "intercitytaxicnt")),
            deluxe_count=to_int_or_none(first_value(row, "besttaxicnt", "deluxeCount")),
            jumbo_count=to_int_or_none(first_value(row, "jumbotaxicnt", "jumboCount")),
            updated_at=parse_kst_datetime(first_value(row, "datetm", "updatedAt")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC taxi status record: {exc}") from exc


def _build_bus_route(row: Mapping[str, Any]) -> BusRoute:
    try:
        return BusRoute(
            provider=Provider.IIAC,
            airport_code="ICN",
            area=strip_or_none(first_value(row, "area")),
            bus_number=str(first_value(row, "busnumber", "busNo", "busNum") or ""),
            bus_class=strip_or_none(first_value(row, "busclass", "busClass")),
            operator=strip_or_none(first_value(row, "buscompany", "company", "operator")),
            platform=strip_or_none(first_value(row, "t1wdayt", "platform", "busstop")),
            adult_fare=to_int_or_none(first_value(row, "adultfare", "adultFare", "fare")),
            route_info=strip_or_none(first_value(row, "routeinfo", "routeInfo", "route")),
            first_time_to_airport=strip_or_none(first_value(row, "toawfirst", "firstTime")),
            last_time_to_airport=strip_or_none(first_value(row, "toawlast", "lastTime")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC bus route record: {exc}") from exc


def _build_world_weather(row: Mapping[str, Any], *, direction: Direction) -> WorldWeather:
    try:
        return WorldWeather(
            direction=direction,
            flight_id=strip_or_none(first_value(row, "flightId", "flight_id", "airFln")),
            airline_name=strip_or_none(first_value(row, "airline", "airlineKorean")),
            airport_code=strip_or_none(first_value(row, "airport", "airportCode")),
            airport_name=strip_or_none(
                first_value(row, "airportNm", "airportName", "airportKorean")
            ),
            scheduled_at=parse_kst_datetime(
                first_value(row, "scheduleDateTime", "scheduledatetime", "scheduletime")
            ),
            estimated_at=parse_kst_datetime(
                first_value(row, "estimatedDateTime", "estimateddatetime", "estimatedtime")
            ),
            terminal=strip_or_none(first_value(row, "terminalid", "terminal")),
            weather=strip_or_none(first_value(row, "weather", "wthr", "weatherStatus")),
            temperature=to_float_or_none(first_value(row, "temperature", "temp", "obsrValue")),
            feels_like=to_float_or_none(first_value(row, "sensorytem", "feelsLike")),
            humidity=to_int_or_none(first_value(row, "humidity", "hum")),
            wind_speed=to_float_or_none(first_value(row, "wind", "windSpeed")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC weather record: {exc}") from exc


def _build_flight_schedule(row: Mapping[str, Any], *, direction: Direction) -> FlightSchedule:
    return FlightSchedule(
        provider=Provider.IIAC,
        direction=direction,
        flight_id=str(first_value(row, "flightId", "flight_id", "fltNo") or ""),
        airline_code=strip_or_none(first_value(row, "airlineCode", "airline")),
        airline_name=strip_or_none(first_value(row, "airlineNm", "airlineName", "airlineKorean")),
        departure_airport_code=strip_or_none(
            first_value(row, "departureAirportCode", "depAirportCode", "airport")
        ),
        arrival_airport_code=strip_or_none(
            first_value(row, "arrivalAirportCode", "arrAirportCode", "airport")
        ),
        scheduled_time=strip_or_none(first_value(row, "scheduleTime", "scheduletime", "std")),
        start_date=strip_or_none(first_value(row, "startDate", "stdate", "effectiveStartDate")),
        end_date=strip_or_none(first_value(row, "endDate", "eddate", "effectiveEndDate")),
        days=strip_or_none(first_value(row, "week", "days", "dayOfWeek")),
        season=strip_or_none(first_value(row, "season", "seasonCode")),
        raw=dict(row),
    )


def _build_service_destination(row: Mapping[str, Any]) -> ServiceDestination:
    try:
        return ServiceDestination(
            airport_code=strip_or_none(first_value(row, "airportCode", "airport_code", "iata")),
            airport_name=strip_or_none(first_value(row, "airport", "airportName", "airportNm")),
            city_code=strip_or_none(first_value(row, "cityCode", "city_code")),
            city_name=strip_or_none(first_value(row, "city", "cityName", "cityNm")),
            country_name=strip_or_none(first_value(row, "country", "countryName", "countryNm")),
            coordinate=Coordinate.from_mapping(row),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(
            f"failed to parse IIAC service destination record: {exc}"
        ) from exc


def _build_facility(row: Mapping[str, Any]) -> AirportFacility:
    try:
        return AirportFacility(
            provider=Provider.IIAC,
            airport_code="ICN",
            terminal=strip_or_none(first_value(row, "terminal", "terminalid", "terno")),
            name=str(first_value(row, "facility_nm", "facilityName", "name", "shopName") or ""),
            category=strip_or_none(first_value(row, "category", "lclas", "facilityType")),
            floor=strip_or_none(first_value(row, "floor", "floorInfo")),
            location=strip_or_none(first_value(row, "location", "loc", "area")),
            address=address_from_mapping(row),
            business_hours=strip_or_none(first_value(row, "operTime", "businessHours", "hours")),
            telephone=strip_or_none(first_value(row, "tel", "telephone", "phone")),
            coordinate=Coordinate.from_mapping(row),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC facility record: {exc}") from exc


def _validate_path_part(value: str) -> None:
    if not _SAFE_PATH_PART.fullmatch(value):
        raise ValueError(f"unsafe IIAC service path component: {value!r}")
