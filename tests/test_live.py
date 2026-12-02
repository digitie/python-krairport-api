from __future__ import annotations

import pytest

from krairport.client import KrairportClient
from krairport.config import KrairportConfig
from krairport.exceptions import KrairportAuthError, KrairportServerError


def _require_live_key(request: pytest.FixtureRequest, marker: str) -> str:
    markexpr = request.config.option.markexpr or ""
    if marker not in markexpr:
        pytest.skip(f"run explicitly with -m {marker}")
    config = KrairportConfig.from_env()
    value = config.kac_service_key
    if not value:
        pytest.skip("DATA_GO_KR_SERVICE_KEY is not set")
    return value


def _skip_unapproved_live_service(exc: Exception) -> None:
    message = str(exc).upper()
    if isinstance(exc, KrairportAuthError) or "SERVICE ACCESS DENIED" in message:
        pytest.skip(f"live service key is not approved for this endpoint: {exc}")
    if isinstance(exc, KrairportServerError) and "NO OPENAPI SERVICE" in message:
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


@pytest.mark.live_kac
async def test_live_kac_parking_fees_returns_data(request: pytest.FixtureRequest) -> None:
    key = _require_live_key(request, "live_kac")
    async with KrairportClient(kac_service_key=key, retries=0) as client:
        fees = await client.parking_fees(airport_code="GMP")
    assert fees
    assert fees[0].airport_code == "GMP"
    assert fees[0].raw


@pytest.mark.live_iiac
async def test_live_iiac_flight_status_reads_a_whole_day(request: pytest.FixtureRequest) -> None:
    """오늘(KST) 인천 출도착 전체. 기본 실행에서 제외되며 GET 약 4회를 쓴다."""
    from datetime import datetime, timedelta, timezone

    service_key = _require_live_key(request, "live_iiac")
    today = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d")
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
