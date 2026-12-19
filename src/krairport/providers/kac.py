"""한국공항공사(KAC) 공급자 어댑터."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, cast

from krairport._convert import first_value, strip_or_none, to_bool_or_none, to_int_or_none
from krairport._drift import (
    SchemaDriftMode,
    SourceFields,
    check_schema_drift,
    validate_schema_drift_mode,
)
from krairport._http import DEFAULT_MAX_RETRY_AFTER, HttpClient, SessionLike
from krairport._parking_pages import collect_parking_pages
from krairport._ratelimit import AsyncTokenBucket
from krairport._routing import ensure_kac_airport
from krairport._time import parse_kst_datetime
from krairport._xml import extract_items
from krairport.enums import Direction, Provider, normalize_direction
from krairport.exceptions import KrairportParseError
from krairport.geo import Coordinate, address_from_mapping
from krairport.models import (
    AircraftAssignment,
    AirportFacility,
    BusRoute,
    Flight,
    FlightSchedule,
    ParkingAreaStatus,
    ParkingFee,
    ParkingRawSet,
    TaxiStatus,
)
from krairport.providers import _source_fields as fields

STATUS_BASE = "https://apis.data.go.kr/B551178/flight-status"
AIRCRAFT_BASE = "http://openapi.airport.co.kr/service/rest/FlightStatusAPLList"
PARKING_FEE_BASE = "http://openapi.airport.co.kr/service/rest/AirportParkingFee"
FLIGHT_SCHEDULE_BASE = "http://openapi.airport.co.kr/service/rest/FlightScheduleList"
PARKING_REALTIME_URL = "https://apis.data.go.kr/B551178/parking-realtime-status/info"
AIRPORT_FACILITIES_BASE = "http://openapi.airport.co.kr/service/rest/AirportFacilities"
AIRPORT_BUS_BASE = "http://openapi.airport.co.kr/service/rest/AirportBusInfo"
JEJU_TAXI_WAIT_BASE = "http://openapi.airport.co.kr/service/rest/taxiWaitInfo"
FLIGHT_STATUS_DETAIL_URL = "https://api.odcloud.kr/api/FlightStatusListDTL/v1/getFlightStatusListDetail"
_SAFE_PATH_PART = re.compile(r"^[A-Za-z0-9_]+$")




class KacClient:
    """한국공항공사 비동기 API 클라이언트."""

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

    async def __aenter__(self) -> KacClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    def _checked(
        self, rows: list[dict[str, Any]], spec: SourceFields,
    ) -> list[dict[str, Any]]:
        check_schema_drift(rows, spec, self._schema_drift)
        return rows

    async def departures(
        self,
        *,
        airport_code: str,
        searchday: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        flight_id: str | None = None,
        flight_unique_id: str | None = None,
        line: str | None = None,
        arr_airport_code: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> list[Flight]:
        code = ensure_kac_airport(airport_code)
        params = {
            "searchday": searchday,
            "from_time": from_time,
            "to_time": to_time,
            "airport_code": code,
            "f_id": flight_unique_id,
            "flight_id": flight_id,
            "line": line,
            "arr_airport_code": arr_airport_code,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_xml(f"{STATUS_BASE}/depart", params)
        return [
            _build_flight(row, airport_code=code, direction=Direction.DEPARTURE)
            for row in self._checked(_flight_list_rows(data, page_no), fields.KAC_FLIGHT)
        ]

    async def arrivals(
        self,
        *,
        airport_code: str,
        searchday: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        flight_id: str | None = None,
        flight_unique_id: str | None = None,
        line: str | None = None,
        dep_airport_code: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 10,
    ) -> list[Flight]:
        code = ensure_kac_airport(airport_code)
        params = {
            "searchday": searchday,
            "from_time": from_time,
            "to_time": to_time,
            "airport_code": code,
            "f_id": flight_unique_id,
            "flight_id": flight_id,
            "line": line,
            "dep_airport_code": dep_airport_code,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_xml(f"{STATUS_BASE}/arrival", params)
        return [
            _build_flight(row, airport_code=code, direction=Direction.ARRIVAL)
            for row in self._checked(_flight_list_rows(data, page_no), fields.KAC_FLIGHT)
        ]

    async def flight_status(
        self,
        *,
        airport_code: str,
        searchday: str,
        num_of_rows: int = 100,
        max_pages: int = 20,
    ) -> list[Flight]:
        """조회일의 출발·도착을 빠짐없이 읽고, 불완전하면 실패한다.

        KAC 게이트웨이는 같은 예정시각 행의 순서를 페이지마다 다르게 정해,
        여러 페이지를 넘기면 경계에서 행이 반복되고 다른 행이 빠진다
        (2026-12-10 김포 실측: 출발 1편·도착 3편 누락).
        그래서 하루가 한 페이지를 넘으면 2페이지를 읽지 않고
        `from_time`/`to_time`(예정시각, 양끝 포함) 구간으로 앞에서부터 읽는다.
        넘친 응답에서는 조회일 행의 가장 늦은 예정시각 분(`t`)보다 이른 행만 받고
        다음 구간을 `t`부터 연다. 같은 분의 행과 다음날 행은 넘치지 않은 응답에서만 받는다.

        받은 행이 정렬·필터 가정과 다르게 빠지거나 겹치면 실패한다. 행은 요청 구간 안이어야 하고,
        다음 구간 총건수는 앞 구간 총건수에서 받은 행 수를 뺀 값이어야 하며, 같은 항공편이 두 번
        오면 중복이고, 받은 행 수의 합이 하루 총건수와 같아야 한다.
        한 분에 한 페이지를 넘는 행이 몰려도 실패한다.

        max_pages는 출발·도착을 합한 HTTP 조회 수 상한이다. HTTP 재시도는 별도다.
        """
        code = ensure_kac_airport(airport_code)
        if not re.fullmatch(r"[0-9]{8}", searchday):
            raise ValueError("searchday는 YYYYMMDD 형식이어야 합니다.")
        datetime.strptime(searchday, "%Y%m%d")
        if type(num_of_rows) is not int or not 1 <= num_of_rows <= 1000:
            raise ValueError("num_of_rows는 1~1000 정수여야 합니다.")
        if type(max_pages) is not int or not 2 <= max_pages <= 100:
            raise ValueError("max_pages는 2~100 정수여야 합니다.")
        flights: list[Flight] = []
        calls = 0

        async def page(
            operation: str, window: tuple[int, int] | None,
        ) -> tuple[list[dict[str, Any]], int, int]:
            nonlocal calls
            if calls >= max_pages:
                raise KrairportParseError("KAC 출도착 페이지 예산 소진: 불완전한 결과")
            params: dict[str, Any] = {
                "airport_code": code, "searchday": searchday,
                "pageNo": 1, "numOfRows": num_of_rows,
            }
            if window is not None:
                params["from_time"] = _hhmm(window[0])
                params["to_time"] = _hhmm(window[1])
            data = await self._http.get_xml(f"{STATUS_BASE}/{operation}", params)
            calls += 1
            rows, total, size = _flight_page_rows(data, 1)
            self._checked(rows, fields.KAC_FLIGHT)
            return rows, total, size

        for direction, operation in [
            (Direction.DEPARTURE, "depart"), (Direction.ARRIVAL, "arrival")
        ]:
            rows, day_total, size = await page(operation, None)
            if day_total > size:
                rows = []
                start = 0
                expected_total: int | None = None
                while True:
                    window = (start, LAST_MINUTE)
                    window_rows, window_total, window_size = await page(operation, window)
                    if expected_total is not None and window_total != expected_total:
                        # 앞 구간에서 받지 않은 행 수가 다음 구간 총건수와 맞아야 한다.
                        # 정렬 가정이 깨졌거나 조회 중 총건수가 바뀌면 여기서 멈춘다
                        # (마지막 합계만으로는 누락과 추가가 서로 상쇄될 수 있다).
                        raise KrairportParseError(
                            "KAC 출도착 시간 구간 총건수가 이어지지 않습니다."
                        )
                    minutes = [_minute_in_window(row, searchday, window) for row in window_rows]
                    if window_total <= window_size:
                        rows.extend(window_rows)
                        break
                    # 다음날(자정 넘김) 행은 to_time 2359 뒤라 다시 열 수 없다.
                    # 넘친 응답에서는 받지 않고, 조회일 행의 가장 늦은 분부터 다시 열어
                    # 마지막 구간에서 받는다.
                    cursor = max(
                        (minute for minute in minutes if minute <= LAST_MINUTE), default=start
                    )
                    if cursor <= start:
                        raise KrairportParseError(
                            "KAC 출도착 1분 구간이 한 페이지를 넘습니다: 불완전한 결과"
                        )
                    accepted = [
                        row for row, minute in zip(window_rows, minutes, strict=True)
                        if minute < cursor
                    ]
                    rows.extend(accepted)
                    expected_total = window_total - len(accepted)
                    start = cursor
                if len(rows) != day_total:
                    raise KrairportParseError("KAC 출도착 시간 구간 합계가 하루 총건수와 다릅니다.")
            identities: set[tuple[str, str, str]] = set()
            flights_by_fid: dict[str, Flight] = {}
            for row in rows:
                flight = _build_flight(row, airport_code=code, direction=direction)
                if not flight.flight_id or flight.scheduled_at is None:
                    raise KrairportParseError("KAC 출도착 편명/예정시각이 없습니다.")
                identity = (("fid", flight.flight_unique_id, flight.flight_id)
                    if flight.flight_unique_id
                    else ("schedule", flight.flight_id, flight.scheduled_at.isoformat()))
                if identity in identities:
                    raise KrairportParseError("KAC 출도착 페이지에 중복 항공편이 있습니다.")
                if flight.flight_unique_id:
                    previous = flights_by_fid.get(flight.flight_unique_id)
                    if previous is not None:
                        _validate_shared_fid(
                            previous, flight, airport_code=code, searchday=searchday,
                        )
                    flights_by_fid.setdefault(flight.flight_unique_id, flight)
                identities.add(identity)
                flights.append(flight)
        return flights

    async def aircraft_assignments(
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
    ) -> list[AircraftAssignment]:
        code = ensure_kac_airport(airport_code) if airport_code else None
        params = {
            "schStTime": sch_st_time,
            "schEdTime": sch_ed_time,
            "schAirCode": code,
            "schFID": flight_unique_id,
            "schFln": flight_id,
            "Line": line,
            "schAPLno": aircraft_registration,
            "schAPM": aircraft_type,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_xml(f"{AIRCRAFT_BASE}/getFlightStatusAPLList", params)
        return [
            _build_aircraft_assignment(row, requested_airport_code=code)
            for row in self._checked(extract_items(data), fields.KAC_AIRCRAFT)
        ]

    async def parking_fees(self, *, airport_code: str | None = None) -> list[ParkingFee]:
        code = ensure_kac_airport(airport_code) if airport_code else None
        params = {"schAirportCode": code}
        data = await self._http.get_xml(f"{PARKING_FEE_BASE}/parkingfee", params)
        rows = self._checked(extract_items(data), fields.KAC_PARKING_FEE)
        return [_build_parking_fee(row, requested_airport_code=code) for row in rows]

    async def flight_schedules(
        self,
        *,
        direction: str | Direction,
        airport_code: str | None = None,
        counterpart_airport_code: str | None = None,
        sch_date: str | None = None,
        airline_code: str | None = None,
        flight_id: str | None = None,
        international: bool = False,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[FlightSchedule]:
        code = ensure_kac_airport(airport_code) if airport_code else None
        operation = "getIflightScheduleList" if international else "getDflightScheduleList"
        direction_value = normalize_direction(direction)
        if direction_value is Direction.DEPARTURE:
            dept_code = code
            arrv_code = counterpart_airport_code
        elif direction_value is Direction.ARRIVAL:
            dept_code = counterpart_airport_code
            arrv_code = code
        params = {
            "schDate": sch_date,
            "schDeptCityCode": dept_code,
            "schArrvCityCode": arrv_code,
            "schAirLine": airline_code,
            "schFlightNum": flight_id,
            "pageNo": page_no,
            "numOfRows": num_of_rows,
        }
        data = await self._http.get_xml(f"{FLIGHT_SCHEDULE_BASE}/{operation}", params)
        return [
            _build_flight_schedule(row, direction=direction_value, international=international)
            for row in self._checked(extract_items(data), fields.KAC_FLIGHT_SCHEDULE)
        ]

    async def parking_status(
        self,
        *,
        airport_code: str,
        page_no: int = 1,
        num_of_rows: int = 100,
        realtime: bool = False,
    ) -> list[ParkingAreaStatus]:
        """공식 주차 GW를 조회한다. 기존 realtime 인자값 모두 같은 주차 현황을 사용한다."""
        code = ensure_kac_airport(airport_code)
        params = {
            "schAirportCode": code, "pageNo": page_no, "numOfRows": num_of_rows, "type": "xml",
        }
        data = await self._http.get_xml(PARKING_REALTIME_URL, params)
        return [
            _build_parking_status(row, requested_airport_code=code)
            for row in self._checked(extract_items(data), fields.KAC_PARKING_STATUS)
        ]

    async def airport_facilities(
        self,
        *,
        airport_code: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[AirportFacility]:
        code = ensure_kac_airport(airport_code) if airport_code else None
        params = {"apcd": code, "pageNo": page_no, "numOfRows": num_of_rows}
        data = await self._http.get_xml(f"{AIRPORT_FACILITIES_BASE}/getAirportFacilities", params)
        return [
            _build_airport_facility(row, requested_airport_code=code)
            for row in self._checked(extract_items(data), fields.KAC_FACILITY)
        ]

    async def airport_buses(
        self,
        *,
        airport_code: str | None = None,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[BusRoute]:
        code = ensure_kac_airport(airport_code) if airport_code else None
        params = {"schAirport": code, "pageNo": page_no, "numOfRows": num_of_rows}
        data = await self._http.get_xml(f"{AIRPORT_BUS_BASE}/businfo", params)
        return [
            _build_bus_route(row, provider=Provider.KAC, airport_code=code)
            for row in self._checked(extract_items(data), fields.KAC_BUS)
        ]

    async def jeju_taxi_wait(
        self,
        *,
        page_no: int = 1,
        num_of_rows: int = 100,
    ) -> list[TaxiStatus]:
        params = {"pageNo": page_no, "numOfRows": num_of_rows}
        data = await self._http.get_xml(f"{JEJU_TAXI_WAIT_BASE}/getJejuTaxiWaitInfo", params)
        return [
            _build_taxi_status(row, provider=Provider.KAC, airport_code="CJU")
            for row in self._checked(extract_items(data), fields.KAC_JEJU_TAXI)
        ]

    async def parking_raw_set(
        self, *, page_size: int = 100, max_pages: int = 10,
    ) -> ParkingRawSet:
        """원천 total·페이지 수신이 일치하는 전체 주차장 원시 집합을 반환한다."""

        async def fetch(page: int, size: int) -> Mapping[str, Any]:
            return await self._http.get_xml(
                PARKING_REALTIME_URL,
                {"pageNo": page, "numOfRows": size, "type": "xml"},
            )

        return await collect_parking_pages(
            fetch, extract_items, provider=Provider.KAC, page_size=page_size, max_pages=max_pages,
        )

    async def raw_items(
        self,
        service: str,
        operation: str,
        params: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """한국공항공사 REST 서비스의 XML 원시 항목을 정규화해 반환한다."""

        _validate_path_part(service)
        _validate_path_part(operation)
        data = await self._http.get_xml(
            f"http://openapi.airport.co.kr/service/rest/{service}/{operation}",
            dict(params or {}),
        )
        return extract_items(data)

    async def flight_status_detail_raw_items(
        self,
        *,
        airport_code: str,
        flight_date: str,
        page: int = 1,
        per_page: int = 1000,
    ) -> list[dict[str, Any]]:
        """한국공항공사 ODCloud 상세 운항정보의 원시 항목을 반환한다.

        FlightStatusListDTL은 api.odcloud.kr에서 {"data": [...]} 형태의
        JSON을 반환하므로 XML을 처리하는 raw_items()와 별도로 요청한다.
        """

        code = ensure_kac_airport(airport_code)
        params = {
            "page": page,
            "perPage": per_page,
            "returnType": "JSON",
            "cond[FLIGHT_DATE::EQ]": flight_date,
            "cond[AIRPORT::EQ]": code,
        }
        data = await self._http.get_json(FLIGHT_STATUS_DETAIL_URL, params)
        items = data.get("data")
        if items is None:
            return []
        if not isinstance(items, list):
            raise KrairportParseError("KAC 상세 운항정보 data 필드가 배열이 아닙니다.")
        return [item for item in items if isinstance(item, dict)]


def _flight_response_body(data: Mapping[str, Any]) -> Mapping[str, Any]:
    response = data.get("response")
    if not isinstance(response, Mapping) or not isinstance(response.get("body"), Mapping):
        raise KrairportParseError("KAC 출도착 페이지 body가 없습니다.")
    header = response.get("header")
    if not isinstance(header, Mapping) or str(header.get("resultCode")) not in {"00", "0"}:
        raise KrairportParseError("KAC 출도착 성공 상태가 없습니다.")
    return cast(Mapping[str, Any], response["body"])


def _flight_list_rows(data: Mapping[str, Any], page_no: int) -> list[dict[str, Any]]:
    body = _flight_response_body(data)
    if any(field in body for field in ("pageNo", "numOfRows", "totalCount")):
        return _flight_page_rows(data, page_no)[0]
    # 과거 단일 페이지 응답은 메타데이터가 없지만 항목의 손상은 허용하지 않는다.
    items = body.get("items")
    if items in (None, ""):
        return []
    if not isinstance(items, Mapping) or (items and "item" not in items):
        raise KrairportParseError("KAC 출도착 항목 구조가 올바르지 않습니다.")
    return extract_items(data)


def _flight_page_rows(
    data: Mapping[str, Any], page_no: int,
) -> tuple[list[dict[str, Any]], int, int]:
    body = _flight_response_body(data)
    numbers = []
    for field in ("pageNo", "numOfRows", "totalCount"):
        value = body.get(field)
        if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,10}", str(value)):
            raise KrairportParseError("KAC 출도착 페이지 메타데이터가 올바르지 않습니다.")
        numbers.append(int(str(value)))
    page, size, total = numbers
    if page != page_no or size < 1 or (total == 0 and page != 1):
        raise KrairportParseError("KAC 출도착 페이지 범위가 올바르지 않습니다.")
    items = body.get("items")
    if total > 0 and not isinstance(items, Mapping):
        raise KrairportParseError("KAC 출도착 페이지 항목이 없습니다.")
    if not isinstance(items, Mapping) and items not in (None, ""):
        raise KrairportParseError("KAC 출도착 페이지 항목 구조가 올바르지 않습니다.")
    rows = extract_items(data)
    if len(rows) != max(0, min(size, total - (page - 1) * size)):
        raise KrairportParseError("KAC 출도착 페이지 항목 수가 맞지 않습니다.")
    return rows, total, size


def _hhmm(minute: int) -> str:
    return f"{minute // 60:02d}{minute % 60:02d}"


LAST_MINUTE = 23 * 60 + 59
#: 조회일 다음날 자정 넘김 편으로 받는 예정시각의 끝(다음날 00:59). 그보다 늦은 다음날 행은 오류다.
NEXT_DAY_LAST_MINUTE = LAST_MINUTE + 60


def _minute_in_window(row: Mapping[str, Any], searchday: str, window: tuple[int, int]) -> int:
    """구간 조회 행의 예정시각을 조회일 0시 기준 분으로 바꾸고 요청 구간 안인지 확인한다.

    다음날 00:00~00:59 행(자정 넘김 편)은 1440분 이후로 센다. 제공기관이 이 행을 어느 구간에 주는지
    밝히지 않으므로 구간 위치는 따지지 않고 합계·중복 검사에 맡긴다.
    """
    try:
        scheduled = parse_kst_datetime(first_value(
            row, "scheduleDateTime", "scheduledatetime", "scheduleDatetime", "scheduletime",
        ), require_time=True)
    except ValueError:
        scheduled = None
    if scheduled is None:
        # 원시 값은 메시지에 넣지 않는다(편명/예정시각 누락 오류와 같은 정책).
        raise KrairportParseError("KAC 출도착 편명/예정시각이 없습니다.") from None
    day = datetime.strptime(searchday, "%Y%m%d").date()
    minute = scheduled.hour * 60 + scheduled.minute
    after_midnight = minute + LAST_MINUTE + 1
    if scheduled.date() == day + timedelta(days=1) and after_midnight <= NEXT_DAY_LAST_MINUTE:
        return after_midnight
    if scheduled.date() != day:
        raise KrairportParseError("KAC 출도착 구간 조회 행의 예정시각이 조회일과 다릅니다.")
    if not window[0] <= minute <= window[1]:
        raise KrairportParseError("KAC 출도착 구간 조회 행이 요청 시간 구간 밖입니다.")
    return minute


def _validate_shared_fid(
    previous: Flight, flight: Flight, *, airport_code: str, searchday: str,
) -> None:
    """같은 fid의 서로 다른 편명은 명시적이고 일관된 공동운항만 허용한다."""
    consistent = (
        previous.codeshare is True and flight.codeshare is True
        and bool(previous.master_flight_id)
        and previous.master_flight_id == flight.master_flight_id
        and previous.scheduled_at == flight.scheduled_at
        and bool(previous.departure_airport_code) and bool(previous.arrival_airport_code)
        and previous.departure_airport_code == flight.departure_airport_code
        and previous.arrival_airport_code == flight.arrival_airport_code
        and (flight.departure_airport_code if flight.direction == Direction.DEPARTURE
             else flight.arrival_airport_code) == airport_code
    )
    if not consistent:
        raise KrairportParseError("KAC 출도착 공동운항 식별 정보가 일치하지 않습니다.")
    expected_io = "O" if flight.direction == Direction.DEPARTURE else "I"
    for item in (previous, flight):
        raw_day = strip_or_none(item.raw.get("searchday"))
        raw_io = strip_or_none(item.raw.get("io"))
        if (raw_day is not None and raw_day != searchday) or (
            raw_io is not None and raw_io != expected_io
        ):
            raise KrairportParseError("KAC 출도착 공동운항 날짜/방향이 일치하지 않습니다.")


def _build_flight(row: Mapping[str, Any], *, airport_code: str, direction: Direction) -> Flight:
    try:
        flight_id = str(
            first_value(row, "flightId", "flightid", "flight_id", "airFln", "schFln") or ""
        )
        scheduled = parse_kst_datetime(
            first_value(
                row,
                "scheduleDateTime",
                "scheduledatetime",
                "scheduleDatetime",
                "scheduletime",
            ), require_time=True,
        )
        estimated = parse_kst_datetime(
            first_value(
                row,
                "estimatedDateTime",
                "estimateddatetime",
                "estimatedDatetime",
                "estimatedtime",
            ), require_time=True,
        )
        return Flight(
            provider=Provider.KAC,
            airport_code=airport_code,
            flight_id=flight_id,
            flight_unique_id=strip_or_none(first_value(row, "f_id", "fid", "schFID")),
            direction=direction,
            airline_name=strip_or_none(
                first_value(row, "airline", "airlineKorean", "airlineEnglish")
            ),
            airline_code=strip_or_none(
                first_value(row, "airlineCode", "airlinecode", "schAirCode")
            ),
            departure_airport_code=strip_or_none(
                first_value(row, "depAirportCode", "dep_airport_code")
            ),
            arrival_airport_code=strip_or_none(
                first_value(row, "arrAirportCode", "arrvAirportCode", "arr_airport_code")
            ),
            departure_airport_name=strip_or_none(first_value(row, "depAirport")),
            arrival_airport_name=strip_or_none(first_value(row, "arrAirport", "arrvAirport")),
            line_type=strip_or_none(first_value(row, "line")),
            scheduled_at=scheduled,
            estimated_at=estimated,
            status_korean=strip_or_none(first_value(row, "rmkKor", "remarkKor", "statusKor")),
            status_english=strip_or_none(first_value(row, "rmkEng", "remarkEng", "statusEng")),
            terminal=strip_or_none(first_value(row, "terminal", "terminalId", "terminalid")),
            gate=strip_or_none(first_value(row, "gate", "gatenumber", "gateNumber")),
            codeshare=to_bool_or_none(first_value(row, "codeshare", "cdsrYn")),
            master_flight_id=strip_or_none(first_value(row, "masterflightid")),
            raw=dict(row),
        )
    except (TypeError, ValueError):
        raise KrairportParseError("KAC 항공편 응답을 해석할 수 없습니다.") from None


def _build_aircraft_assignment(
    row: Mapping[str, Any], *, requested_airport_code: str | None
) -> AircraftAssignment:
    try:
        airport_code = strip_or_none(first_value(row, "airport", "airportCode", "schAirCode"))
        return AircraftAssignment(
            airport_code=airport_code or requested_airport_code or "",
            flight_id=str(first_value(row, "airFln", "flightId", "flight_id", "schFln") or ""),
            flight_unique_id=strip_or_none(first_value(row, "f_id", "fid", "schFID")),
            aircraft_registration=strip_or_none(
                first_value(row, "aplRegNo", "aircraftRegistration", "schAPLno")
            ),
            aircraft_type=strip_or_none(first_value(row, "aircraftType", "aircrafttype", "schAPM")),
            airline_name=strip_or_none(
                first_value(row, "airlineKorean", "airlineEnglish", "airline")
            ),
            scheduled_at=parse_kst_datetime(
                first_value(row, "scheduleDateTime", "scheduledatetime", "scheduletime")
            ),
            estimated_at=parse_kst_datetime(
                first_value(row, "estimatedDateTime", "estimateddatetime", "estimatedtime")
            ),
            gate=strip_or_none(
                first_value(row, "boardingKor", "boardingEng", "gate", "gatenumber")
            ),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse KAC aircraft record: {exc}") from exc


def _parking_fee_integer(value: Any) -> int | None:
    """없는 값과 0을 구별하고 음수·소수 요금을 절삭하여 정상 요금으로 만들지 않는다."""
    text = strip_or_none(value)
    if text is None:
        return None
    if not text.isascii() or re.fullmatch(r"[0-9,]+", text) is None:
        raise ValueError("주차요금 필드는 0 이상의 정수여야 합니다.")
    if "," in text and re.fullmatch(r"[1-9][0-9]{0,2}(?:,[0-9]{3})+", text) is None:
        return None
    normalized = text.replace(",", "")
    return int(normalized)


def _build_parking_fee(row: Mapping[str, Any], *, requested_airport_code: str | None) -> ParkingFee:
    try:
        airport_code = strip_or_none(first_value(row, "airportCode", "schAirportCode"))
        return ParkingFee(
            airport_code=airport_code or requested_airport_code or "",
            parking_name=strip_or_none(
                first_value(row, "parkingParkingName", "parkingName", "parkingArea", "parkingDiv")
            ),
            small_basic_minutes=_parking_fee_integer(first_value(row, "parkingBasicM")),
            small_basic_fee=_parking_fee_integer(first_value(row, "parkingBasicAccount")),
            large_basic_minutes=_parking_fee_integer(first_value(row, "parkingBasicMd")),
            large_basic_fee=_parking_fee_integer(first_value(row, "parkingBasicAccountd")),
            small_daily_max_fee=_parking_fee_integer(
                first_value(
                    row, "parkingMaxAccount", "parkingDayMaxAccount", "parkingOneDayAccount"
                )
            ),
            large_daily_max_fee=_parking_fee_integer(
                first_value(
                    row, "parkingMaxAccountd", "parkingDayMaxAccountd", "parkingOneDayAccountd"
                )
            ),
            airport_name=strip_or_none(first_value(row, "siteName")),
            small_free_minutes=_parking_fee_integer(first_value(row, "parkingFreeM")),
            small_unit_minutes=_parking_fee_integer(first_value(row, "parkingMinuteM")),
            small_unit_fee=_parking_fee_integer(first_value(row, "parkingMinuteAccount")),
            large_free_minutes=_parking_fee_integer(first_value(row, "parkingFreeMd")),
            large_unit_minutes=_parking_fee_integer(first_value(row, "parkingMinuteMd")),
            large_unit_fee=_parking_fee_integer(first_value(row, "parkingMinuteAccountd")),
            small_holiday_free_minutes=_parking_fee_integer(first_value(row, "parkingHoliFreeM")),
            small_holiday_basic_minutes=_parking_fee_integer(first_value(row, "parkingHoliBasicM")),
            small_holiday_basic_fee=_parking_fee_integer(
                first_value(row, "parkingHoliBasicAccount")
            ),
            small_holiday_unit_minutes=_parking_fee_integer(first_value(row, "parkingHoliMinuteM")),
            small_holiday_unit_fee=_parking_fee_integer(
                first_value(row, "parkingHoliMinuteAccount")
            ),
            small_holiday_daily_max_fee=_parking_fee_integer(
                first_value(row, "parkingHoliMaxAccount")
            ),
            large_holiday_free_minutes=_parking_fee_integer(first_value(row, "parkingHoliFreeMd")),
            large_holiday_basic_minutes=_parking_fee_integer(
                first_value(row, "parkingHoliBasicMd")
            ),
            large_holiday_basic_fee=_parking_fee_integer(
                first_value(row, "parkingHoliBasicAccountd")
            ),
            large_holiday_unit_minutes=_parking_fee_integer(
                first_value(row, "parkingHoliMinuteMd")
            ),
            large_holiday_unit_fee=_parking_fee_integer(
                first_value(row, "parkingHoliMinuteAccountd")
            ),
            large_holiday_daily_max_fee=_parking_fee_integer(
                first_value(row, "parkingHoliMaxAccountd")
            ),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse KAC parking fee record: {exc}") from exc


def _build_flight_schedule(
    row: Mapping[str, Any], *, direction: Direction, international: bool
) -> FlightSchedule:
    return FlightSchedule(
        provider=Provider.KAC,
        direction=direction,
        flight_id=str(first_value(row, "domesticNum", "internationalNum", "flightNum") or ""),
        airline_code=strip_or_none(first_value(row, "airlineKorean", "airlineEnglish", "airline")),
        airline_name=strip_or_none(first_value(row, "airlineKorean", "airlineEnglish")),
        departure_airport_code=strip_or_none(
            first_value(row, "startcity", "schDeptCityCode", "deptCityCode")
        ),
        arrival_airport_code=strip_or_none(
            first_value(row, "arrivalcity", "schArrvCityCode", "arrvCityCode")
        ),
        scheduled_time=strip_or_none(first_value(row, "domesticStartTime", "internationalTime")),
        start_date=strip_or_none(first_value(row, "domesticStdate", "internationalStdate")),
        end_date=strip_or_none(first_value(row, "domesticEddate", "internationalEddate")),
        days=strip_or_none(first_value(row, "domesticMon", "internationalMon", "days")),
        season="international" if international else "domestic",
        raw=dict(row),
    )


def _build_parking_status(
    row: Mapping[str, Any], *, requested_airport_code: str
) -> ParkingAreaStatus:
    try:
        updated_at = parse_kst_datetime(first_value(row, "sysGetdate", "datetm", "updateTime"))
        if updated_at is None:
            day = strip_or_none(row.get("parkingGetdate"))
            clock = strip_or_none(row.get("parkingGettime"))
            if day is not None and clock is not None:
                try:
                    updated_at = parse_kst_datetime(f"{day} {clock}", require_time=True)
                except (TypeError, ValueError, OverflowError):
                    raise KrairportParseError(
                        "failed to parse KAC parking observation timestamp"
                    ) from None
        return ParkingAreaStatus(
            airport_code=str(
                first_value(row, "airportCode", "parkingAirportCode", "schAirportCode")
                or requested_airport_code
            ),
            terminal=strip_or_none(first_value(row, "terminal", "terminalId")),
            parking_area=str(
                first_value(
                    row, "parkingName", "parkingArea", "parkingAirportName",
                    "parkingAirportCodeName",
                ) or ""
            ),
            occupied=to_int_or_none(
                first_value(row, "parkingOccupiedSpace", "occupied", "parkingIstay")
            ),
            capacity=to_int_or_none(
                first_value(row, "parkingTotalSpace", "capacity", "parkingFullSpace")
            ),
            updated_at=updated_at,
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse KAC parking status record: {exc}") from exc


def _build_airport_facility(
    row: Mapping[str, Any], *, requested_airport_code: str | None
) -> AirportFacility:
    try:
        return AirportFacility(
            provider=Provider.KAC,
            airport_code=strip_or_none(first_value(row, "apcd", "airportCode"))
            or requested_airport_code,
            terminal=strip_or_none(first_value(row, "terminal", "terminalId")),
            name=str(first_value(row, "facilityNm", "facilityName", "name") or ""),
            category=strip_or_none(first_value(row, "lclas", "category", "facilityType")),
            floor=strip_or_none(first_value(row, "floor", "floorInfo")),
            location=strip_or_none(first_value(row, "loc", "location", "area")),
            address=address_from_mapping(row),
            business_hours=strip_or_none(first_value(row, "operTime", "businessHours")),
            telephone=strip_or_none(first_value(row, "tel", "telephone", "phone")),
            coordinate=Coordinate.from_mapping(row),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse KAC airport facility record: {exc}") from exc


def _build_bus_route(
    row: Mapping[str, Any], *, provider: Provider, airport_code: str | None
) -> BusRoute:
    try:
        return BusRoute(
            provider=provider,
            airport_code=strip_or_none(first_value(row, "airportCode", "schAirport"))
            or airport_code,
            area=strip_or_none(first_value(row, "area", "region")),
            bus_number=str(first_value(row, "busnumber", "busNo", "busNum") or ""),
            bus_class=strip_or_none(first_value(row, "busclass", "busClass", "busType")),
            operator=strip_or_none(first_value(row, "company", "operator", "busCompany")),
            platform=strip_or_none(first_value(row, "t1wdayt", "platform", "rideLocation")),
            adult_fare=to_int_or_none(first_value(row, "adultfare", "adultFare", "fare")),
            route_info=strip_or_none(first_value(row, "routeinfo", "routeInfo", "route")),
            first_time_to_airport=strip_or_none(first_value(row, "toawfirst", "firstTime")),
            last_time_to_airport=strip_or_none(first_value(row, "toawlast", "lastTime")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse KAC bus route record: {exc}") from exc


def _build_taxi_status(
    row: Mapping[str, Any], *, provider: Provider, airport_code: str | None
) -> TaxiStatus:
    try:
        return TaxiStatus(
            provider=provider,
            airport_code=airport_code,
            terminal=strip_or_none(first_value(row, "terno", "terminal", "terminalId")),
            stand=strip_or_none(first_value(row, "stand", "taxistand", "bestVantaxistand")),
            seoul_count=to_int_or_none(first_value(row, "seoultaxicnt", "seoulCount")),
            incheon_count=to_int_or_none(first_value(row, "incheontaxicnt", "incheonCount")),
            gyeonggi_count=to_int_or_none(first_value(row, "gyenggitaxicnt", "gyeonggiCount")),
            intercity_count=to_int_or_none(first_value(row, "intercitytaxicnt", "intercityCount")),
            deluxe_count=to_int_or_none(first_value(row, "besttaxicnt", "deluxeCount")),
            jumbo_count=to_int_or_none(first_value(row, "jumbotaxicnt", "jumboCount")),
            updated_at=parse_kst_datetime(first_value(row, "datetm", "updatedAt", "sysGetdate")),
            raw=dict(row),
        )
    except (TypeError, ValueError) as exc:
        raise KrairportParseError(f"failed to parse taxi status record: {exc}") from exc


def _validate_path_part(value: str) -> None:
    if not _SAFE_PATH_PART.fullmatch(value):
        raise ValueError(f"unsafe KAC service path component: {value!r}")
