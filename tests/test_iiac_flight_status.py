"""IIAC 하루 출도착 전체 조회를 실제 공개 행(2026-12-02 인천)으로 고정한다."""

import json
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from krairport import KrairportClient
from krairport.exceptions import (
    KrairportParseError,
    KrairportRateLimitError,
    KrairportServerError,
    UnsupportedAirportError,
)
from tests.conftest import FakeResponse, FakeSession

FIXTURE = Path(__file__).parent / "fixtures" / "iiac_icn_flights_20261202.json"


def _recorded() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _page(
    rows: list[dict[str, Any]], *, page: int = 1, size: int = 1000, total: int | None = None,
    items: Any = None,
) -> FakeResponse:
    body: dict[str, Any] = {
        "items": rows if items is None else items,
        "numOfRows": size,
        "pageNo": page,
        "totalCount": len(rows) if total is None else total,
    }
    return FakeResponse(json_data={
        "response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."}, "body": body},
    })


async def _status(session: FakeSession, **kwargs: Any) -> list[Any]:
    async with KrairportClient(
        iiac_service_key="offline-key", session=session, retries=0,
    ) as client:
        return await client.iiac.flight_status(searchday="20261202", **kwargs)


async def test_recorded_rows_are_preserved_with_codeshare_roles_and_routes() -> None:
    recorded = _recorded()
    departures, arrivals = recorded["departure"], recorded["arrival"]
    session = FakeSession([_page(departures), _page(arrivals)])

    flights = await _status(session)

    assert [flight.flight_id for flight in flights] == [
        row["flightId"] for row in departures + arrivals
    ]
    rows = departures + arrivals
    assert all(flight.raw == row for flight, row in zip(flights, rows, strict=True))
    assert [call.url.rsplit("/", 1)[-1] for call in session.calls] == [
        "getPassengerDeparturesDeOdp", "getPassengerArrivalsDeOdp",
    ]
    params = session.calls[0].params
    assert params["searchday"] == "20261202"
    assert (params["from_time"], params["to_time"]) == ("0000", "2400")
    assert (params["lang"], params["inqtimechcd"], params["type"]) == ("K", "E", "json")
    assert (params["pageNo"], params["numOfRows"]) == (1, 1000)

    by_id = {(str(flight.direction), flight.flight_id): flight for flight in flights}
    master = by_id[("departure", "QR859")]
    slave = by_id[("departure", "BA2293")]
    assert master.codeshare is False and master.master_flight_id is None
    assert slave.codeshare is True and slave.master_flight_id == "QR859"
    assert slave.flight_unique_id != master.flight_unique_id  # IIAC는 판매편마다 fid가 다르다.
    assert slave.scheduled_at == master.scheduled_at
    assert master.scheduled_at.isoformat() == "2026-12-02T00:20:00+09:00"
    assert master.estimated_at.isoformat() == "2026-12-02T00:12:00+09:00"
    assert (master.departure_airport_code, master.arrival_airport_code) == ("ICN", "DOH")
    assert (master.departure_airport_name, master.arrival_airport_name) == (None, "도하")
    assert master.status_korean == "출발" and master.status_english is None
    assert master.line_type == "I" and master.terminal == "P01" and master.gate == "31"
    assert master.airline_code is None

    arrival = by_id[("arrival", "CX426")]
    assert (arrival.departure_airport_code, arrival.arrival_airport_code) == ("HKG", "ICN")
    assert (arrival.departure_airport_name, arrival.arrival_airport_name) == ("홍콩", None)
    assert by_id[("departure", "VS209")].status_korean == "지연"
    assert by_id[("departure", "HU450")].status_korean is None  # 원천 remark null
    assert by_id[("departure", "9H8382")].airline_name is None  # 원천 airline null
    assert by_id[("departure", "KE1401")].line_type == "D"


async def test_pages_are_read_to_the_end_across_directions() -> None:
    recorded = _recorded()
    departures, arrivals = recorded["departure"], recorded["arrival"]
    responses = [
        _page(departures[0:10], page=1, size=10, total=len(departures)),
        _page(departures[10:20], page=2, size=10, total=len(departures)),
        _page(departures[20:], page=3, size=10, total=len(departures)),
        _page(arrivals),
    ]
    session = FakeSession(responses)

    flights = await _status(session, num_of_rows=10)

    assert len(flights) == len(departures) + len(arrivals)
    assert [call.params["pageNo"] for call in session.calls] == [1, 2, 3, 1]


async def test_facade_routes_icn_to_iiac_with_full_day_default() -> None:
    recorded = _recorded()
    session = FakeSession([_page(recorded["departure"]), _page(recorded["arrival"])])
    async with KrairportClient(
        iiac_service_key="offline-key", session=session, retries=0,
    ) as client:
        flights = await client.flight_status(airport_code="ICN", searchday=date(2026, 12, 2))
    assert len(flights) == len(recorded["departure"]) + len(recorded["arrival"])
    assert session.calls[0].params["numOfRows"] == 1000
    assert session.calls[0].url.startswith("https://apis.data.go.kr/B551177/")


@pytest.mark.parametrize("items", [[], "", None])
async def test_empty_day_is_an_empty_list(items: Any) -> None:
    session = FakeSession([_page([], total=0, items=items), _page([], total=0, items=items)])
    assert await _status(session) == []
    assert len(session.calls) == 2


def _mutate(fault: str, rows: list[dict[str, Any]]) -> list[FakeResponse]:
    """정상 출발 페이지를 하나씩 깨뜨린다. 도착 페이지는 뒤에 붙는다(도달하면 안 된다)."""
    rows = deepcopy(rows)
    by_id = {row["flightId"]: row for row in rows}
    if fault == "missing_flight_id":
        by_id["QR859"]["flightId"] = ""
    elif fault == "date_only_schedule":
        by_id["QR859"]["scheduleDateTime"] = "20261202"
    elif fault == "hhmm_schedule":
        by_id["QR859"]["scheduleDateTime"] = "0020"
    elif fault == "missing_schedule":
        by_id["QR859"]["scheduleDateTime"] = None
    elif fault == "unknown_codeshare_role":
        by_id["BA2293"]["codeshare"] = "Partner"
    elif fault == "slave_without_master_id":
        by_id["BA2293"]["masterflightid"] = ""
    elif fault == "slave_self_master":
        by_id["BA2293"]["masterflightid"] = "BA2293"
    elif fault == "master_with_master_id":
        by_id["QR859"]["masterflightid"] = "XX1"
    elif fault == "slave_master_absent":
        by_id["BA2293"]["masterflightid"] = "ZZ999"
    elif fault == "slave_master_other_time":
        by_id["BA2293"]["scheduleDateTime"] = "202612020025"
    elif fault == "slave_master_other_route":
        by_id["BA2293"]["airportCode"] = "LHR"
    elif fault == "duplicate_row":
        rows[1] = deepcopy(rows[0])
    elif fault == "non_object_item":
        rows[0] = "QR859"  # type: ignore[call-overload]
    return [_page(rows)]


@pytest.mark.parametrize("fault", [
    "missing_flight_id", "date_only_schedule", "hhmm_schedule", "missing_schedule",
    "unknown_codeshare_role", "slave_without_master_id", "slave_self_master",
    "master_with_master_id", "slave_master_absent", "slave_master_other_time",
    "slave_master_other_route", "duplicate_row", "non_object_item",
])
async def test_row_drift_fails_the_whole_lookup(fault: str) -> None:
    recorded = _recorded()
    session = FakeSession([*_mutate(fault, recorded["departure"]), _page(recorded["arrival"])])
    with pytest.raises(KrairportParseError) as caught:
        await _status(session)
    assert "offline-key" not in str(caught.value)
    assert len(session.calls) == 1


def _envelope(body: dict[str, Any]) -> FakeResponse:
    return FakeResponse(json_data={"response": {"header": {"resultCode": "00"}, "body": body}})


@pytest.mark.parametrize("response", [
    FakeResponse(json_data={"response": {"body": {"items": [], "pageNo": 1,
                                                  "numOfRows": 10, "totalCount": 0}}}),
    FakeResponse(json_data={"header": {"resultCode": "00"}}),
    _envelope({"items": [], "numOfRows": 10, "totalCount": 0}),
    _envelope({"items": [], "pageNo": 1, "numOfRows": "10", "totalCount": True}),
    _envelope({"items": [], "pageNo": 1, "numOfRows": 10.0, "totalCount": 0}),
    _envelope({"items": [], "pageNo": 2, "numOfRows": 10, "totalCount": 0}),
    _envelope({"items": [], "pageNo": 1, "numOfRows": 0, "totalCount": 0}),
    _envelope({"items": [], "pageNo": 1, "numOfRows": 10, "totalCount": 3}),
    _envelope({"items": 7, "pageNo": 1, "numOfRows": 10, "totalCount": 0}),
])
async def test_page_envelope_drift_is_a_parse_error(response: FakeResponse) -> None:
    with pytest.raises(KrairportParseError):
        await _status(FakeSession([response]))


async def test_page_metadata_change_mid_read_fails() -> None:
    rows = _recorded()["departure"]
    session = FakeSession([
        _page(rows[:10], page=1, size=10, total=len(rows)),
        _page(rows[10:20], page=2, size=10, total=len(rows) + 1),
    ])
    with pytest.raises(KrairportParseError, match="변경"):
        await _status(session, num_of_rows=10)


async def test_truncated_page_fails_instead_of_returning_a_partial_day() -> None:
    rows = _recorded()["departure"]
    session = FakeSession([_page(rows[:5], page=1, size=10, total=len(rows))])
    with pytest.raises(KrairportParseError, match="항목 수"):
        await _status(session, num_of_rows=10)


async def test_page_budget_exhaustion_fails() -> None:
    rows = _recorded()["departure"]
    session = FakeSession([
        _page(rows[:10], page=1, size=10, total=len(rows)),
        _page(rows[10:20], page=2, size=10, total=len(rows)),
    ])
    with pytest.raises(KrairportParseError, match="예산"):
        await _status(session, num_of_rows=10, max_pages=2)
    assert len(session.calls) == 2


async def test_single_item_object_is_accepted() -> None:
    row = deepcopy(next(r for r in _recorded()["departure"] if r["flightId"] == "9H8382"))
    session = FakeSession([
        _page([], total=1, items={"item": row}),
        _page([], total=0),
    ])
    flights = await _status(session)
    assert [flight.flight_id for flight in flights] == ["9H8382"]


async def test_gateway_limits_and_failures_keep_their_error_classes() -> None:
    limited = FakeResponse(json_data={"response": {"header": {
        "resultCode": "22", "resultMsg": "LIMITED NUMBER OF SERVICE REQUESTS EXCEEDS ERROR."}}})
    with pytest.raises(KrairportRateLimitError):
        await _status(FakeSession([limited]))
    failed = FakeResponse(status_code=503, text="unavailable")
    with pytest.raises(KrairportServerError):
        await _status(FakeSession([failed]))


@pytest.mark.parametrize("kwargs", [
    {"searchday": "2026-12-02"}, {"searchday": "20261332"}, {"num_of_rows": 0},
    {"num_of_rows": 1001}, {"max_pages": 1}, {"lang": "C"},
])
async def test_invalid_arguments_are_rejected_before_any_call(kwargs: dict[str, Any]) -> None:
    session = FakeSession([])
    arguments = {"searchday": "20261202", **kwargs}
    async with KrairportClient(
        iiac_service_key="offline-key", session=session, retries=0,
    ) as client:
        with pytest.raises(ValueError):
            await client.iiac.flight_status(**arguments)
    assert session.calls == []


async def test_non_icn_airport_is_rejected() -> None:
    async with KrairportClient(iiac_service_key="offline-key", session=FakeSession([])) as client:
        with pytest.raises(UnsupportedAirportError):
            await client.iiac.flight_status(airport_code="GMP", searchday="20261202")


async def test_english_remark_goes_to_status_english() -> None:
    row = deepcopy(next(r for r in _recorded()["departure"] if r["flightId"] == "HU450"))
    row["remark"] = "DEPARTED"
    session = FakeSession([_page([row]), _page([])])
    flights = await _status(session, lang="E")
    assert flights[0].status_english == "DEPARTED" and flights[0].status_korean is None
    assert session.calls[0].params["lang"] == "E"
