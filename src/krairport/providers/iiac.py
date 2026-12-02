"""인천국제공항공사(IIAC) 공급자 어댑터."""

from __future__ import annotations

import re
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
_SAFE_PATH_PART = re.compile(r"^[A-Za-z0-9_]+$")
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
        rows = _extract_items(data)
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
        return [_build_flight(row, direction=Direction.DEPARTURE) for row in rows]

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
        return [_build_flight(row, direction=Direction.ARRIVAL) for row in rows]

    async def flight_status(
        self,
        *,
        searchday: str,
        airport_code: str = "ICN",
        num_of_rows: int = 1000,
        max_pages: int = 20,
        lang: str = "K",
    ) -> list[Flight]:
        """조회일(KST) 인천 여객편 출발·도착 전체를 끝까지 읽고, 불완전하면 실패한다.

        `StatusOfPassengerFlightsDeOdp`를 0000~2400·변경시각 기준(`inqtimechcd=E`)으로 부른다.
        max_pages는 출발·도착을 합한 논리 페이지 상한이다. HTTP 재시도는 별도다.
        공동운항 판매편(`codeshare=Slave`)은 행 그대로 보존하고, 대표 운항편(`Master`)이 같은
        방향·예정시각·상대 공항으로 응답 안에 있어야 한다. 병합은 소비자의 몫이다.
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
        flights: list[Flight] = []
        calls = 0
        for direction, operation in (
            (Direction.DEPARTURE, "getPassengerDeparturesDeOdp"),
            (Direction.ARRIVAL, "getPassengerArrivalsDeOdp"),
        ):
            page_no = 1
            expected: tuple[int, int] | None = None
            identities: set[tuple[str, ...]] = set()
            direction_flights: list[Flight] = []
            while True:
                if calls >= max_pages:
                    raise KrairportParseError("IIAC 출도착 페이지 예산 소진: 불완전한 결과")
                data = await self._http.get_json(f"{DETAILED_FLIGHTS_BASE}/{operation}", {
                    "type": "json", "searchday": searchday, "from_time": "0000",
                    "to_time": "2400", "lang": lang, "inqtimechcd": "E",
                    "pageNo": page_no, "numOfRows": num_of_rows,
                })
                calls += 1
                rows, total, size = _flight_status_page(data, page_no)
                if expected is not None and (total, size) != expected:
                    raise KrairportParseError("IIAC 출도착 페이지 범위가 조회 중 변경되었습니다.")
                expected = (total, size)
                for row in rows:
                    flight = _build_status_flight(row, direction=direction, lang=lang)
                    identity = (
                        ("fid", flight.flight_unique_id, flight.flight_id)
                        if flight.flight_unique_id
                        else ("schedule", flight.flight_id, str(flight.scheduled_at))
                    )
                    if identity in identities:
                        raise KrairportParseError("IIAC 출도착 페이지에 중복 항공편이 있습니다.")
                    identities.add(identity)
                    direction_flights.append(flight)
                if page_no * size >= total:
                    break
                page_no += 1
            _validate_codeshare_masters(direction_flights)
            flights.extend(direction_flights)
        return flights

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
    if items is None:
        return []
    if isinstance(items, Mapping):
        candidates = as_list(items.get("item"))
    else:
        candidates = as_list(items)

    rows: list[dict[str, Any]] = []
    for item in candidates:
        if not isinstance(item, dict):
            raise KrairportParseError("JSON item is not an object")
        rows.append(item)
    return rows


def _build_flight(row: Mapping[str, Any], *, direction: Direction) -> Flight:
    try:
        flight_id = str(first_value(row, "flightId", "flight_id", "airFln", "airfln") or "")
        return Flight(
            provider=Provider.IIAC,
            airport_code="ICN",
            flight_id=flight_id,
            flight_unique_id=strip_or_none(first_value(row, "f_id", "fid", "ufid")),
            direction=direction,
            airline_name=strip_or_none(
                first_value(row, "airline", "airlineKorean", "airlineEnglish", "airlineNm")
            ),
            airline_code=strip_or_none(first_value(row, "airlineCode", "airline")),
            departure_airport_code=strip_or_none(
                first_value(row, "airport", "departureAirportCode", "depAirportCode")
            ),
            arrival_airport_code=strip_or_none(
                first_value(row, "arrivedKor", "arrAirportCode", "destinationAirportCode")
            ),
            scheduled_at=parse_kst_datetime(
                first_value(row, "scheduleDateTime", "scheduledatetime", "scheduletime")
            ),
            estimated_at=parse_kst_datetime(
                first_value(row, "estimatedDateTime", "estimateddatetime", "estimatedtime")
            ),
            status_korean=strip_or_none(first_value(row, "remarkKor", "rmkKor", "statusKor")),
            status_english=strip_or_none(first_value(row, "remarkEng", "rmkEng", "statusEng")),
            terminal=strip_or_none(first_value(row, "terminalid", "terminalId", "terminal")),
            gate=strip_or_none(first_value(row, "gatenumber", "gateNumber", "gate")),
            codeshare=to_bool_or_none(first_value(row, "codeshare", "cdsrYn")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse IIAC flight record: {exc}") from exc


def _flight_status_page(
    data: Mapping[str, Any], page_no: int,
) -> tuple[list[dict[str, Any]], int, int]:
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
    if not all(isinstance(item, dict) for item in candidates):
        raise KrairportParseError("IIAC 출도착 항목이 객체가 아닙니다.")
    if len(candidates) != max(0, min(size, total - (page - 1) * size)):
        raise KrairportParseError("IIAC 출도착 페이지 항목 수가 맞지 않습니다.")
    return candidates, total, size


def _build_status_flight(row: Mapping[str, Any], *, direction: Direction, lang: str) -> Flight:
    """DeOdp 한 행. `airport`/`airportCode`는 상대 공항이고 인천 쪽은 코드만 채운다."""
    flight_id = strip_or_none(row.get("flightId"))
    try:
        scheduled = parse_kst_datetime(row.get("scheduleDateTime"), require_time=True)
        estimated = parse_kst_datetime(row.get("estimatedDateTime"), require_time=True)
    except (TypeError, ValueError):
        raise KrairportParseError("IIAC 항공편 시각을 해석할 수 없습니다.") from None
    if flight_id is None or scheduled is None:
        raise KrairportParseError("IIAC 출도착 편명/예정시각이 없습니다.")
    role = strip_or_none(row.get("codeshare"))
    codeshare = None if role is None else _CODESHARE_ROLES.get(role.upper())
    if role is not None and codeshare is None:
        raise KrairportParseError("IIAC 공동운항 구분 값이 올바르지 않습니다.")
    master = strip_or_none(row.get("masterflightid"))
    if codeshare is True and (master is None or master == flight_id):
        raise KrairportParseError("IIAC 공동운항 판매편에 대표 운항편명이 없습니다.")
    if codeshare is not True and master is not None:
        raise KrairportParseError("IIAC 공동운항이 아닌 행에 대표 운항편명이 있습니다.")
    counterpart_code = strip_or_none(row.get("airportCode"))
    counterpart_name = strip_or_none(row.get("airport"))
    departing = direction is Direction.DEPARTURE
    remark = strip_or_none(row.get("remark"))
    try:
        return Flight(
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
        raise KrairportParseError("IIAC 항공편 응답을 해석할 수 없습니다.") from None


def _validate_codeshare_masters(flights: list[Flight]) -> None:
    """판매편마다 같은 방향·예정시각·노선의 대표 운항편이 응답 안에 있어야 한다."""
    masters = {
        (flight.flight_id, flight.scheduled_at): flight
        for flight in flights if flight.codeshare is False
    }
    for flight in flights:
        if flight.codeshare is not True:
            continue
        master = masters.get((flight.master_flight_id or "", flight.scheduled_at))
        if master is None or (
            master.departure_airport_code, master.arrival_airport_code,
        ) != (flight.departure_airport_code, flight.arrival_airport_code):
            raise KrairportParseError("IIAC 공동운항 판매편과 대표 운항편이 일치하지 않습니다.")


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
    return ServiceDestination(
        airport_code=strip_or_none(first_value(row, "airportCode", "airport_code", "iata")),
        airport_name=strip_or_none(first_value(row, "airport", "airportName", "airportNm")),
        city_code=strip_or_none(first_value(row, "cityCode", "city_code")),
        city_name=strip_or_none(first_value(row, "city", "cityName", "cityNm")),
        country_name=strip_or_none(first_value(row, "country", "countryName", "countryNm")),
        coordinate=Coordinate.from_mapping(row),
        raw=dict(row),
    )


def _build_facility(row: Mapping[str, Any]) -> AirportFacility:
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


def _validate_path_part(value: str) -> None:
    if not _SAFE_PATH_PART.fullmatch(value):
        raise ValueError(f"unsafe IIAC service path component: {value!r}")
