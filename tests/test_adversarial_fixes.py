from __future__ import annotations

import importlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfoNotFoundError

import pytest

from krairport import Coordinate, KrairportClient, KrairportConfig, redact_sensitive
from krairport._http import HttpClient, _raise_for_data_result, _response_json
from krairport.client import _use_detailed
from krairport.exceptions import (
    KrairportAuthError,
    KrairportParseError,
    KrairportRateLimitError,
    KrairportServerError,
)
from krairport.providers.iiac import IiacClient, _extract_items
from krairport.providers.kac import KacClient
from tests.conftest import FakeResponse, FakeSession


async def test_iiac_departures_and_arrivals_parse_real_deodp_rows() -> None:
    fixture_path = Path(__file__).parent / "fixtures" / "iiac_icn_flights_20261202.json"
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    dep_rows = data["departure"][:2]
    arr_rows = data["arrival"][:2]

    def envelope(items: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "response": {
                "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE"},
                "body": {"items": {"item": items}},
            }
        }

    session = FakeSession(
        [
            FakeResponse(json_data=envelope(dep_rows)),
            FakeResponse(json_data=envelope(arr_rows)),
        ]
    )
    client = IiacClient("IIAC_KEY", session=session, retries=0)

    departures = await client.departures(airport_code="ICN", searchday="20261202", detailed=True)
    assert len(departures) == 2
    master, slave = departures
    assert master.codeshare is False
    assert master.airline_name == "카타르항공"
    assert master.airline_code is None
    assert master.departure_airport_code == "ICN"
    assert master.arrival_airport_code == "DOH"
    assert master.arrival_airport_name == "도하"
    assert master.status_korean == "출발"
    assert master.status_english is None
    assert master.line_type == "I"
    assert slave.codeshare is True
    assert slave.master_flight_id == "QR859"

    arrivals = await client.arrivals(
        airport_code="ICN", searchday="20261202", lang="E", detailed=True
    )
    assert len(arrivals) == 2
    assert arrivals[0].arrival_airport_code == "ICN"
    assert arrivals[0].departure_airport_code == arr_rows[0]["airportCode"]
    assert arrivals[0].departure_airport_name == arr_rows[0]["airport"]
    assert arrivals[0].codeshare in {True, False}
    if arr_rows[0].get("remark"):
        assert arrivals[0].status_english == arr_rows[0]["remark"]


@pytest.mark.parametrize(
    ("code", "auth_msg", "exc_type"),
    [
        ("30", "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", KrairportAuthError),
        ("22", "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR", KrairportRateLimitError),
        (
            "23",
            "LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR",
            KrairportRateLimitError,
        ),
        ("01", "APPLICATION_ERROR", KrairportServerError),
        ("05", "DEADLINE_HAS_EXPIRED_ERROR", KrairportServerError),
    ],
)
def test_response_json_falls_back_to_openapi_xml_gateway_error(
    code: str, auth_msg: str, exc_type: type[Exception]
) -> None:
    xml_error = (
        "<OpenAPI_ServiceResponse><cmmMsgHeader>"
        f"<errMsg>SERVICE ERROR</errMsg><returnAuthMsg>{auth_msg}</returnAuthMsg>"
        f"<returnReasonCode>{code}</returnReasonCode>"
        "</cmmMsgHeader></OpenAPI_ServiceResponse>"
    )
    response = FakeResponse(status_code=200, text=xml_error)
    with pytest.raises(exc_type):
        _response_json(response)


def test_raise_for_data_result_ignores_null_result_code() -> None:
    _raise_for_data_result({"response": {"header": {"resultCode": None, "resultMsg": None}}})


def test_config_repr_hides_service_keys() -> None:
    config = KrairportConfig(
        kac_service_key="SUPER_SECRET_KAC",
        iiac_service_key="SUPER_SECRET_IIAC",
    )
    rendered = repr(config)
    assert "SUPER_SECRET_KAC" not in rendered
    assert "SUPER_SECRET_IIAC" not in rendered


def test_config_env_file_precedence_prefers_closer_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = tmp_path / "parent"
    child = parent / "child"
    child.mkdir(parents=True)
    (parent / ".env").write_text("DATA_GO_KR_SERVICE_KEY=FROM_PARENT_ENV\n", encoding="utf-8")
    (parent / ".env.local").write_text(
        "DATA_GO_KR_SERVICE_KEY=FROM_PARENT_LOCAL\n", encoding="utf-8"
    )
    (child / ".env").write_text("DATA_GO_KR_SERVICE_KEY=FROM_CHILD_ENV\n", encoding="utf-8")

    monkeypatch.delenv("DATA_GO_KR_SERVICE_KEY", raising=False)
    monkeypatch.chdir(child)
    assert KrairportConfig.from_env().kac_service_key == "FROM_CHILD_ENV"

    (child / ".env.local").write_text(
        "DATA_GO_KR_SERVICE_KEY=FROM_CHILD_LOCAL\n", encoding="utf-8"
    )
    assert KrairportConfig.from_env().kac_service_key == "FROM_CHILD_LOCAL"


def test_iiac_extract_items_handles_empty_string_containers() -> None:
    assert _extract_items({"response": {"body": {"items": ""}}}) == []
    assert _extract_items({"response": {"body": {"items": "   "}}}) == []
    assert _extract_items({"response": {"body": {"items": {"item": ""}}}}) == []


def test_use_detailed_compares_against_kst(monkeypatch: pytest.MonkeyPatch) -> None:
    # UTC 2026-04-30 16:00 == KST 2026-05-01 01:00
    fixed_kst = datetime(2026, 5, 1, 1, 0, tzinfo=timezone(timedelta(hours=9)))

    class _FakeDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return fixed_kst if tz is not None else datetime(2026, 4, 30, 16, 0)

    monkeypatch.setattr("krairport.client.datetime", _FakeDatetime)
    assert _use_detailed("20260501", None) is False
    assert _use_detailed("20260430", None) is True


def test_coordinate_from_mapping_supports_dms_and_minus_180() -> None:
    dms = Coordinate.from_mapping({"lat": "34° 45' 36\" N", "lon": "127° 37' 00\" E"})
    assert dms is not None
    assert round(dms.lat, 4) == 34.76
    assert round(dms.lon, 4) == 127.6167

    hemi = Coordinate.from_mapping({"lat": "37.56 N", "lon": "126.79 E"})
    assert hemi is not None
    assert hemi.lat == pytest.approx(37.56)
    assert hemi.lon == pytest.approx(126.79)

    antimeridian = Coordinate.from_mapping({"lat": "0", "lon": "-180.0"})
    assert antimeridian is not None
    assert antimeridian.lon == -180.0


async def test_facility_and_destination_invalid_coordinate_raises_parse_error() -> None:
    bad_json = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": [{"facility_nm": "Shop", "lat": "999", "lon": "126.0"}]}},
        }
    }
    bad_dest = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": [{"airportCode": "NRT", "lat": "999", "lon": "126.0"}]}},
        }
    }
    iiac = IiacClient(
        "IIAC_KEY",
        session=FakeSession([FakeResponse(json_data=bad_json), FakeResponse(json_data=bad_dest)]),
        retries=0,
    )
    with pytest.raises(KrairportParseError):
        await iiac.facilities()
    with pytest.raises(KrairportParseError):
        await iiac.service_destinations()

    bad_xml = (
        "<response><header><resultCode>00</resultCode></header>"
        "<body><items><item><facilityNm>Shop</facilityNm>"
        "<lat>999</lat><lon>126.0</lon></item></items></body></response>"
    )
    kac = KacClient("KAC_KEY", session=FakeSession([FakeResponse(text=bad_xml)]), retries=0)
    with pytest.raises(KrairportParseError):
        await kac.airport_facilities(airport_code="GMP")


async def test_client_aclose_ownership_and_try_finally() -> None:
    kac = KacClient("KAC_KEY", session=FakeSession([]), retries=0)
    iiac = IiacClient("IIAC_KEY", session=FakeSession([]), retries=0)
    original_kac_limiter = kac._http.rate_limiter
    original_iiac_limiter = iiac._http.rate_limiter

    async with KrairportClient(kac_client=kac, iiac_client=iiac):
        assert kac._http.rate_limiter is original_kac_limiter
        assert iiac._http.rate_limiter is original_iiac_limiter

    assert kac._http._closed is False
    assert iiac._http._closed is False

    # Owned clients: if kac.aclose() raises, iiac.aclose() still runs.
    owned = KrairportClient("KAC_KEY", "IIAC_KEY", session=FakeSession([]), retries=0)
    iiac_closed = False

    async def boom() -> None:
        raise RuntimeError("kac close failed")

    async def mark_closed() -> None:
        nonlocal iiac_closed
        iiac_closed = True

    owned.kac.aclose = boom  # type: ignore[method-assign]
    owned.iiac.aclose = mark_closed  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="kac close failed"):
        await owned.aclose()
    assert iiac_closed is True


async def test_taxi_status_strips_whitespace_for_cju() -> None:
    xml = (
        "<response><header><resultCode>00</resultCode></header>"
        "<body><items><item><stand>1</stand><seoultaxicnt>4</seoultaxicnt>"
        "</item></items></body></response>"
    )
    session = FakeSession([FakeResponse(text=xml)])
    client = KrairportClient("KAC_KEY", "IIAC_KEY", session=session, retries=0)
    rows = await client.taxi_status(airport_code=" cju ")
    assert len(rows) == 1
    assert rows[0].seoul_count == 4


async def test_iter_pages_rejects_non_positive_max_pages() -> None:
    client = KrairportClient("KAC_KEY", "IIAC_KEY", session=FakeSession([]), retries=0)
    called = False

    async def fetch_page(*, page_no: int, num_of_rows: int) -> list[int]:
        nonlocal called
        called = True
        return [1]

    with pytest.raises(ValueError, match="max_pages"):
        _ = [page async for page in client.iter_pages(fetch_page, max_pages=0)]
    assert called is False


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"retries": -1}, "retries"),
        ({"retries": True}, "retries"),
        ({"timeout": 0}, "timeout"),
        ({"timeout": -5.0}, "timeout"),
        ({"timeout": float("nan")}, "timeout"),
        ({"timeout": float("inf")}, "timeout"),
    ],
)
def test_http_client_validates_timeout_and_retries(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        HttpClient("KEY", session=FakeSession([]), **kwargs)


async def test_debug_redacts_kac_iiac_keys_and_error_secrets() -> None:
    redacted = redact_sensitive(
        {"kac_service_key": "KAC_SECRET", "iiac_service_key": "IIAC_SECRET", "safe": "ok"}
    )
    assert redacted == {
        "kac_service_key": "<REDACTED>",
        "iiac_service_key": "<REDACTED>",
        "safe": "ok",
    }

    client = KrairportClient("MY_KAC_SECRET", "MY_IIAC_SECRET", session=FakeSession([]), retries=0)

    async def exploding_departures(**_: Any) -> list[Any]:
        raise RuntimeError("boom with MY_KAC_SECRET and MY_IIAC_SECRET")

    client.departures = exploding_departures  # type: ignore[method-assign]
    run = await client.debug_departures(airport_code="GMP")
    assert run.error is not None
    assert "MY_KAC_SECRET" not in run.error["message"]
    assert "MY_IIAC_SECRET" not in run.error["message"]


async def test_kac_flight_status_detail_handles_null_and_invalid_data() -> None:
    session = FakeSession(
        [
            FakeResponse(json_data={"data": None}),
            FakeResponse(json_data={"data": "not-a-list"}),
        ]
    )
    kac = KacClient("KAC_KEY", session=session, retries=0)
    rows = await kac.flight_status_detail_raw_items(airport_code="GMP", flight_date="20260430")
    assert rows == []
    with pytest.raises(KrairportParseError):
        await kac.flight_status_detail_raw_items(airport_code="GMP", flight_date="20260430")


def test_fixture_writer_rejects_path_traversal(tmp_path: Path) -> None:
    tools_dir = Path(__file__).resolve().parents[1] / "tools" / "streamlit_debug_ui"
    sys.path.insert(0, str(tools_dir))
    try:
        fixture_writer = importlib.import_module("fixture_writer")
        with pytest.raises(ValueError, match="unsafe function_name"):
            fixture_writer.save_fixture(
                base_dir=tmp_path,
                function_name="../escape",
                case_name="sample",
                description="desc",
                input_data={},
                request_data={},
                response_data={},
                parsed_result=[],
                processed_result=[],
            )
    finally:
        sys.path.remove(str(tools_dir))


def test_time_kst_zoneinfo_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import krairport._time as time_mod

    def raise_not_found(_name: str) -> Any:
        raise ZoneInfoNotFoundError("Asia/Seoul")

    monkeypatch.setattr("zoneinfo.ZoneInfo", raise_not_found)
    reloaded = importlib.reload(time_mod)
    try:
        assert reloaded.KST.utcoffset(None) == timedelta(hours=9)
    finally:
        monkeypatch.undo()
        importlib.reload(time_mod)
