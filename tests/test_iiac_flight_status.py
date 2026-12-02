"""IIAC 하루 출도착 전체 조회를 실제 공개 행(2026-12-02 인천)으로 고정한다."""

import json
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from krairport import FlightStatusReport, KrairportClient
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
    return (await _report(session, **kwargs)).flights


async def _report(session: FakeSession, **kwargs: Any) -> FlightStatusReport:
    async with KrairportClient(
        iiac_service_key="offline-key", session=session, retries=0,
    ) as client:
        return await client.iiac.flight_status_report(searchday="20261202", **kwargs)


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
    assert (params["lang"], params["inqtimechcd"], params["type"]) == ("K", "S", "json")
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


def _departures_with(mutate: Any) -> list[FakeResponse]:
    """출발 페이지 한 장을 고친 뒤 정상 도착 페이지를 붙인다."""
    recorded = _recorded()
    rows = deepcopy(recorded["departure"])
    mutate(rows, {row["flightId"]: row for row in rows})
    return [_page(rows), _page(recorded["arrival"])]


def _set(flight_id: str, field: str, value: Any) -> Any:
    def mutate(_rows: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]) -> None:
        by_id[flight_id][field] = value
    return mutate


@pytest.mark.parametrize(("mutate", "reason"), [
    (_set("HU450", "flightId", ""), "missing_flight_id"),
    (_set("HU450", "scheduleDateTime", None), "missing_schedule"),
    (_set("HU450", "scheduleDateTime", "20261202"), "bad_schedule"),
    (_set("HU450", "scheduleDateTime", "2026120299"), "bad_schedule"),
    (lambda rows, _by_id: rows.__setitem__(0, "QR859"), "not_object"),
])
async def test_a_bad_row_is_dropped_and_counted_not_the_whole_day(mutate: Any, reason: str) -> None:
    session = FakeSession(_departures_with(mutate))
    report = await _report(session)
    recorded = _recorded()
    assert len(report.flights) == len(recorded["departure"]) + len(recorded["arrival"]) - 1
    assert report.dropped_rows == {reason: 1}
    assert len(session.calls) == 2


async def test_strict_mode_keeps_the_old_hard_failure() -> None:
    session = FakeSession(_departures_with(_set("HU450", "flightId", "")))
    with pytest.raises(KrairportParseError) as caught:
        await _report(session, strict=True)
    assert "offline-key" not in str(caught.value)


@pytest.mark.parametrize(("value", "expected"), [
    ("2120", "2026-12-02T21:20:00+09:00"),           # HHMM은 조회일 기준
    ("2400", "2026-12-03T00:00:00+09:00"),           # 24:00 = 다음 날 00:00
    ("202612022400", "2026-12-03T00:00:00+09:00"),
])
async def test_hhmm_and_2400_times_parse_against_searchday(value: str, expected: str) -> None:
    session = FakeSession(_departures_with(_set("HU450", "scheduleDateTime", value)))
    report = await _report(session)
    flight = next(f for f in report.flights if f.flight_id == "HU450")
    assert flight.scheduled_at.isoformat() == expected
    assert report.dropped_rows == {}


async def test_unparseable_estimate_keeps_the_row_without_it() -> None:
    session = FakeSession(_departures_with(_set("HU450", "estimatedDateTime", "soon")))
    report = await _report(session)
    assert next(f for f in report.flights if f.flight_id == "HU450").estimated_at is None
    assert report.flagged_rows == {"bad_estimated": 1}


@pytest.mark.parametrize("mutate", [
    _set("BA2293", "masterflightid", ""),
    _set("BA2293", "masterflightid", "BA2293"),
    _set("BA2293", "masterflightid", "ZZ999"),                 # 다른 방향·전날 등 응답 밖
    _set("BA2293", "scheduleDateTime", "202612020025"),        # 자정·일정 변경으로 시각이 다름
    _set("BA2293", "airportCode", "LHR"),                      # 경유지가 다른 노선
])
async def test_orphan_codeshare_stays_its_own_row(mutate: Any) -> None:
    report = await _report(FakeSession(_departures_with(mutate)))
    orphan = next(f for f in report.flights if f.flight_id == "BA2293")
    assert orphan.codeshare is True and orphan.master_flight_id is None
    assert report.orphan_codeshares == 1
    others = [f for f in report.flights if f.master_flight_id == "QR859"]
    assert len(others) == 5  # 나머지 판매편 관계는 그대로


async def test_slaves_of_a_dropped_master_become_orphans() -> None:
    report = await _report(FakeSession(_departures_with(_set("QR859", "flightId", ""))))
    assert report.dropped_rows == {"missing_flight_id": 1}
    assert report.orphan_codeshares == 6


async def test_master_without_codeshare_field_still_anchors_its_slaves() -> None:
    def mutate(_rows: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]) -> None:
        del by_id["QR859"]["codeshare"]
    report = await _report(FakeSession(_departures_with(mutate)))
    assert report.orphan_codeshares == 0
    assert next(f for f in report.flights if f.flight_id == "QR859").codeshare is None


async def test_strict_mode_rejects_orphan_codeshares() -> None:
    session = FakeSession(_departures_with(_set("BA2293", "masterflightid", "ZZ999")))
    with pytest.raises(KrairportParseError):
        await _report(session, strict=True)


async def test_master_naming_itself_is_accepted_and_other_master_ids_are_flagged() -> None:
    report = await _report(FakeSession(_departures_with(_set("QR859", "masterflightid", "QR859"))))
    assert next(f for f in report.flights if f.flight_id == "QR859").master_flight_id == "QR859"
    assert report.flagged_rows == {} and report.orphan_codeshares == 0
    report = await _report(FakeSession(_departures_with(_set("QR859", "masterflightid", "XX1"))))
    assert next(f for f in report.flights if f.flight_id == "QR859").master_flight_id is None
    assert report.flagged_rows == {"master_id_on_operating_row": 1}


async def test_unknown_codeshare_role_is_flagged_and_kept() -> None:
    report = await _report(FakeSession(_departures_with(_set("BA2293", "codeshare", "Partner"))))
    flight = next(f for f in report.flights if f.flight_id == "BA2293")
    assert flight.codeshare is None
    assert report.flagged_rows == {"unknown_codeshare": 1}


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


async def test_page_shift_rereads_the_direction_once() -> None:
    recorded = _recorded()
    rows = recorded["departure"]
    session = FakeSession([
        _page(rows[:10], page=1, size=10, total=len(rows)),
        _page(rows[10:20], page=2, size=10, total=len(rows) + 1),   # 조회 중 총건수 변경
        _page(rows[:10], page=1, size=10, total=len(rows)),
        _page(rows[10:20], page=2, size=10, total=len(rows)),
        _page(rows[20:], page=3, size=10, total=len(rows)),
        _page(recorded["arrival"][:10], page=1, size=10, total=len(recorded["arrival"])),
        _page(recorded["arrival"][10:], page=2, size=10, total=len(recorded["arrival"])),
    ])
    report = await _report(session, num_of_rows=10)
    assert report.rereads == 1
    assert len(report.flights) == len(rows) + len(recorded["arrival"])
    assert [call.params["pageNo"] for call in session.calls] == [1, 2, 1, 2, 3, 1, 2]


async def test_duplicate_row_rereads_then_fails_if_it_persists() -> None:
    rows = deepcopy(_recorded()["departure"])
    rows[1] = deepcopy(rows[0])
    session = FakeSession([_page(rows), _page(rows)])
    with pytest.raises(KrairportParseError, match="다시 읽어도"):
        await _report(session)
    assert len(session.calls) == 2


async def test_truncated_page_fails_instead_of_returning_a_partial_day() -> None:
    rows = _recorded()["departure"]
    session = FakeSession([_page(rows[:5], page=1, size=10, total=len(rows))])
    with pytest.raises(KrairportParseError, match="항목 수"):
        await _status(session, num_of_rows=10)


async def test_page_budget_is_checked_from_total_count_after_page_one() -> None:
    rows = _recorded()["departure"]
    session = FakeSession([_page(rows[:10], page=1, size=10, total=len(rows))])
    with pytest.raises(KrairportParseError, match="예산"):
        await _status(session, num_of_rows=10, max_pages=2)   # 22행 = 3페이지 > 2
    assert len(session.calls) == 1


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
    with pytest.raises(KrairportRateLimitError) as daily:
        await _status(FakeSession([limited]))
    assert daily.value.provider_code == "22"
    per_second = FakeResponse(json_data={"OpenAPI_ServiceResponse": {"cmmMsgHeader": {
        "returnReasonCode": "23",
        "returnAuthMsg": "LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR"}}})
    with pytest.raises(KrairportRateLimitError) as caught:
        await _status(FakeSession([per_second]))
    assert caught.value.provider_code == "23"
    with pytest.raises(KrairportRateLimitError) as http:
        await _status(FakeSession([FakeResponse(status_code=429, text="slow down")]))
    assert http.value.provider_code is None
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


async def test_facade_report_for_kac_wraps_the_strict_gateway_read() -> None:
    recorded = _recorded()
    session = FakeSession([_page(recorded["departure"]), _page(recorded["arrival"])])
    async with KrairportClient(
        kac_service_key="k", iiac_service_key="k", session=session, retries=0,
    ) as client:
        icn = await client.flight_status_report(airport_code="ICN", searchday="20261202")

        async def fake_kac(**kwargs: Any) -> list[Any]:
            assert kwargs["num_of_rows"] == 100 and kwargs["searchday"] == "20261202"
            return icn.flights[:1]

        client.kac.flight_status = fake_kac  # type: ignore[method-assign]
        gmp = await client.flight_status_report(airport_code="GMP", searchday=date(2026, 12, 2))
    assert gmp.flights == icn.flights[:1]
    counts = (gmp.dropped_rows, gmp.flagged_rows, gmp.orphan_codeshares, gmp.rereads)
    assert counts == ({}, {}, 0, 0)
