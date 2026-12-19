from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

from krairport.client import KrairportClient
from krairport.config import KrairportConfig
from krairport.exceptions import (
    KrairportAuthError,
    KrairportNetworkError,
    KrairportServerError,
)
from krairport.parking import parse_parking_lot, parse_parking_observation

_KST = timezone(timedelta(hours=9))


def _require_live_key(request: pytest.FixtureRequest, marker: str) -> str:
    markexpr = request.config.option.markexpr or ""
    if marker not in markexpr:
        pytest.skip(f"run explicitly with -m {marker}")
    env_name = "KAC_SERVICE_KEY" if marker == "live_kac" else "IIAC_SERVICE_KEY"
    direct = os.getenv(env_name, "").strip()
    if direct:
        return direct
    config = KrairportConfig.from_env()
    value = config.kac_service_key if marker == "live_kac" else config.iiac_service_key
    if not value:
        pytest.skip(f"DATA_GO_KR_SERVICE_KEY or {env_name} is not set")
    return value


def _skip_unapproved_live_service(exc: Exception) -> None:
    message = str(exc).upper()
    if isinstance(exc, KrairportAuthError) or "SERVICE ACCESS DENIED" in message:
        pytest.skip(f"live service key is not approved for this endpoint: {exc}")
    if isinstance(exc, KrairportServerError) and (
        "NO OPENAPI SERVICE" in message or "장애" in message
    ):
        pytest.skip(f"live service is not accessible with the configured key: {exc}")
    raise exc


@pytest.mark.live_kac
async def test_live_kac_departures_smoke(request: pytest.FixtureRequest) -> None:
    service_key = _require_live_key(request, "live_kac")
    async with KrairportClient(
        kac_service_key=service_key, iiac_service_key=None, retries=0
    ) as client:
        try:
            rows = await client.departures(airport_code="GMP", num_of_rows=1)
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert isinstance(rows, list)
        if rows:
            assert rows[0].flight_id
            assert rows[0].raw


@pytest.mark.live_kac
async def test_live_kac_arrivals_smoke(request: pytest.FixtureRequest) -> None:
    service_key = _require_live_key(request, "live_kac")
    async with KrairportClient(
        kac_service_key=service_key, iiac_service_key=None, retries=0
    ) as client:
        try:
            rows = await client.arrivals(airport_code="GMP", num_of_rows=1)
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert isinstance(rows, list)
        if rows:
            assert rows[0].flight_id
            assert rows[0].direction == "arrival"
            assert rows[0].raw


@pytest.mark.live_kac
async def test_live_kac_flight_status_smoke(request: pytest.FixtureRequest) -> None:
    service_key = _require_live_key(request, "live_kac")
    today = datetime.now(_KST).strftime("%Y%m%d")
    async with KrairportClient(
        kac_service_key=service_key, iiac_service_key=None, retries=0, max_rps=2.0
    ) as client:
        try:
            flights = await client.kac.flight_status(
                airport_code="GMP",
                searchday=today,
            )
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert isinstance(flights, list)
        assert flights
        assert flights[0].provider == "kac"
        assert flights[0].airport_code == "GMP"
        assert flights[0].flight_id


@pytest.mark.live_kac
async def test_live_kac_parking_status_smoke(request: pytest.FixtureRequest) -> None:
    service_key = _require_live_key(request, "live_kac")
    async with KrairportClient(
        kac_service_key=service_key, iiac_service_key=None, retries=0
    ) as client:
        try:
            rows = await client.parking_status(airport_code="GMP", num_of_rows=5)
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert isinstance(rows, list)
        assert rows
        assert rows[0].airport_code == "GMP"
        assert rows[0].raw


@pytest.mark.live_kac
async def test_live_kac_parking_raw_set_and_parse(request: pytest.FixtureRequest) -> None:
    service_key = _require_live_key(request, "live_kac")
    async with KrairportClient(
        kac_service_key=service_key, iiac_service_key=None, retries=0
    ) as client:
        try:
            raw_set = await client.parking_raw_set(provider="kac", page_size=100, max_pages=5)
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert raw_set.provider == "kac"
        assert raw_set.items
        lot = parse_parking_lot(raw_set.items[0], provider="kac")
        obs = parse_parking_observation(raw_set.items[0], provider="kac")
        assert lot.airport_code
        assert obs.lot.airport_code == lot.airport_code


@pytest.mark.live_kac
async def test_live_kac_parking_fees_returns_data(request: pytest.FixtureRequest) -> None:
    key = _require_live_key(request, "live_kac")
    async with KrairportClient(kac_service_key=key, retries=0, timeout=5.0) as client:
        try:
            fees = await client.parking_fees(airport_code="GMP")
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)
        except KrairportNetworkError as exc:
            pytest.skip(f"legacy openapi.airport.co.kr endpoint is unreachable: {exc}")
    assert fees
    assert fees[0].airport_code == "GMP"
    assert fees[0].raw


@pytest.mark.live_iiac
async def test_live_iiac_departures_and_arrivals_smoke(request: pytest.FixtureRequest) -> None:
    """실제 IIAC DeOdp 출발/도착 응답(codeshare=Master/Slave, remark, airportCode)을 검증한다."""
    service_key = _require_live_key(request, "live_iiac")
    today = datetime.now(_KST).strftime("%Y%m%d")
    async with KrairportClient(
        kac_service_key=None, iiac_service_key=service_key, retries=0
    ) as client:
        try:
            departures = await client.departures(
                airport_code="ICN",
                searchday=today,
                use_detailed=True,
                num_of_rows=5,
            )
            arrivals = await client.arrivals(
                airport_code="ICN",
                searchday=today,
                use_detailed=True,
                num_of_rows=5,
            )
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert departures
        assert departures[0].provider == "iiac"
        assert departures[0].departure_airport_code == "ICN"
        assert departures[0].arrival_airport_code is not None
        assert departures[0].codeshare in {True, False, None}

        assert arrivals
        assert arrivals[0].provider == "iiac"
        assert arrivals[0].arrival_airport_code == "ICN"
        assert arrivals[0].departure_airport_code is not None
        assert arrivals[0].codeshare in {True, False, None}


@pytest.mark.live_iiac
async def test_live_iiac_parking_status_smoke(request: pytest.FixtureRequest) -> None:
    service_key = _require_live_key(request, "live_iiac")
    async with KrairportClient(
        kac_service_key=None, iiac_service_key=service_key, retries=0
    ) as client:
        try:
            rows = await client.parking_status(num_of_rows=1)
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert isinstance(rows, list)
        assert rows
        assert rows[0].raw


@pytest.mark.live_iiac
async def test_live_iiac_parking_raw_set_and_parse(request: pytest.FixtureRequest) -> None:
    service_key = _require_live_key(request, "live_iiac")
    async with KrairportClient(
        kac_service_key=None, iiac_service_key=service_key, retries=0
    ) as client:
        try:
            raw_set = await client.parking_raw_set(provider="iiac", page_size=100, max_pages=5)
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert raw_set.provider == "iiac"
        assert raw_set.items
        lot = parse_parking_lot(raw_set.items[0], provider="iiac")
        obs = parse_parking_observation(raw_set.items[0], provider="iiac")
        assert lot.airport_code == "ICN"
        assert obs.lot.airport_code == "ICN"


@pytest.mark.live_iiac
async def test_live_iiac_parking_fees_smoke(request: pytest.FixtureRequest) -> None:
    service_key = _require_live_key(request, "live_iiac")
    async with KrairportClient(
        kac_service_key=None, iiac_service_key=service_key, retries=0
    ) as client:
        try:
            fees = await client.iiac_parking_fees()
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

        assert fees
        assert all(fee.charge_id and fee.parking_names for fee in fees)


@pytest.mark.live_iiac
async def test_live_iiac_flight_status_reads_a_whole_day(request: pytest.FixtureRequest) -> None:
    """오늘(KST) 인천 출도착 전체. 기본 실행에서 제외되며 GET 약 4회를 쓴다."""
    service_key = _require_live_key(request, "live_iiac")
    today = datetime.now(_KST).strftime("%Y%m%d")
    async with KrairportClient(
        kac_service_key=None, iiac_service_key=service_key, retries=0, max_rps=1.0
    ) as client:
        try:
            report = await client.iiac.flight_status_report(searchday=today)
        except (KrairportAuthError, KrairportServerError) as exc:
            _skip_unapproved_live_service(exc)

    flights = report.flights
    assert flights
    assert {str(flight.direction) for flight in flights} == {"departure", "arrival"}
    assert all(flight.scheduled_at is not None for flight in flights)
    # 실제 응답에서 판매편은 거의 모두 응답 안의 대표 운항편에 묶인다.
    sales = [flight for flight in flights if flight.codeshare is True]
    assert sales and report.orphan_codeshares <= len(sales) // 20
    assert sum(report.dropped_rows.values()) <= len(flights) // 100
