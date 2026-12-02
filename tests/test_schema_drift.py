"""원천 형식 변경(schema drift)을 조용히 None으로 넘기지 않는지 확인한다."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest

from krairport import KrairportClient, KrairportParseError, KrairportSchemaDriftError
from krairport._drift import SourceFields, check_schema_drift
from krairport.providers import IiacClient, KacClient
from krairport.providers import _source_fields as source_fields
from tests.conftest import FakeResponse, FakeSession

LIVE = Path(__file__).parent / "data" / "live_20261202"
SRC = Path(__file__).parents[1] / "src" / "krairport" / "providers"
SPEC = SourceFields(
    endpoint="test-op",
    fields={"name": ("nm", "name"), "count": ("cnt",)},
    known_keys=frozenset({"extra"}),
)


def _live(name: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads((LIVE / name).read_text(encoding="utf-8"))
    return rows


def _xml(rows: list[dict[str, Any]]) -> str:
    items = "".join(
        "<item>" + "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in row.items()) + "</item>"
        for row in rows
    )
    return (
        "<response><header><resultCode>00</resultCode></header>"
        f"<body><items>{items}</items></body></response>"
    )


def _json(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": rows, "totalCount": len(rows)},
        }
    }


def _all_specs() -> list[SourceFields]:
    return [
        value for value in vars(source_fields).values() if isinstance(value, SourceFields)
    ]


def test_empty_response_and_empty_values_are_not_drift() -> None:
    check_schema_drift([], SPEC)
    check_schema_drift([{"nm": "", "cnt": None}], SPEC)


def test_sparse_field_missing_only_in_some_rows_is_not_drift() -> None:
    check_schema_drift([{"nm": "a", "cnt": "1"}, {"name": "b"}], SPEC)


def test_field_missing_from_every_row_raises_with_aliases_and_new_keys() -> None:
    rows = [{"name": "비밀값", "count_v2": "7", "extra": "x"}, {"name": "b", "count_v2": "8"}]
    with pytest.raises(KrairportSchemaDriftError) as caught:
        check_schema_drift(rows, SPEC)
    error = caught.value
    assert isinstance(error, KrairportParseError)
    assert error.endpoint == "test-op"
    assert error.missing_fields == {"count": ("cnt",)}
    assert error.unexpected_keys == ("count_v2",)
    message = str(error)
    assert "count(cnt)" in message and "count_v2" in message
    assert "비밀값" not in message and "7" not in message


def test_unexpected_keys_are_capped() -> None:
    rows = [{"nm": "a", **{f"k{i:02d}": i for i in range(30)}}]
    with pytest.raises(KrairportSchemaDriftError) as caught:
        check_schema_drift(rows, SPEC)
    assert len(caught.value.unexpected_keys) == 10


def test_warn_mode_logs_instead_of_raising(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="krairport"):
        check_schema_drift([{"nm": "a"}], SPEC, "warn")
    assert "count(cnt)" in caplog.text


def test_invalid_mode_is_rejected() -> None:
    with pytest.raises(ValueError):
        KacClient("KEY", schema_drift="ignore")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        KrairportClient(kac_service_key="KEY", schema_drift="off")  # type: ignore[arg-type]


@pytest.mark.parametrize("spec", _all_specs(), ids=lambda spec: spec.endpoint)
def test_every_alias_is_read_by_the_provider_parser(spec: SourceFields) -> None:
    """표가 파서와 따로 놀면 검사가 무의미하다. 모든 alias가 파서 문자열 인자에 있어야 한다."""

    source = (SRC / "kac.py").read_text(encoding="utf-8") + (SRC / "iiac.py").read_text(
        encoding="utf-8"
    )
    literals = set(re.findall(r'"([A-Za-z_]+)"', source))
    for aliases in spec.fields.values():
        assert set(aliases) <= literals, aliases


@pytest.mark.parametrize(
    "name", ["kac_flight_status_depart_gmp.json", "kac_flight_status_arrival_cju.json"]
)
def test_live_kac_flight_rows_match_current_aliases(name: str) -> None:
    check_schema_drift(_live(name), source_fields.KAC_FLIGHT)


def test_observed_kac_codeshare_fixture_matches_current_aliases() -> None:
    path = Path(__file__).parent / "fixtures" / "kac_gmp_codeshare_20261025.json"
    check_schema_drift(json.loads(path.read_text(encoding="utf-8")), source_fields.KAC_FLIGHT)


def test_live_kac_parking_rows_match_current_aliases() -> None:
    check_schema_drift(_live("kac_parking_realtime_gmp.json"), source_fields.KAC_PARKING_STATUS)


def test_live_iiac_parking_rows_expose_existing_alias_mismatch() -> None:
    """실제 IIAC 주차 응답은 parkingarea(면수)·parking(점유)이다. 파서는 그 키를 읽지 않는다.

    감지 전에는 occupied·capacity가 조용히 None이 됐다.
    파서 정정 전까지 이 시험이 그 사실을 고정한다.
    """

    with pytest.raises(KrairportSchemaDriftError) as caught:
        check_schema_drift(_live("iiac_tracking_parking.json"), source_fields.IIAC_PARKING_STATUS)
    assert set(caught.value.missing_fields) == {"occupied", "capacity"}
    assert "parkingarea" in caught.value.unexpected_keys


async def test_renamed_kac_flight_key_fails_the_call_instead_of_returning_none() -> None:
    rows = [
        {("schdDt" if key == "scheduledatetime" else key): value for key, value in row.items()}
        for row in _live("kac_flight_status_depart_gmp.json")
    ]
    client = KacClient("KEY", session=FakeSession([FakeResponse(text=_xml(rows))]), retries=0)
    with pytest.raises(KrairportSchemaDriftError) as caught:
        await client.departures(airport_code="GMP")
    assert "scheduled_at" in caught.value.missing_fields
    assert "schdDt" in caught.value.unexpected_keys


async def test_live_kac_flight_rows_parse_through_client() -> None:
    rows = _live("kac_flight_status_depart_gmp.json")
    client = KacClient("KEY", session=FakeSession([FakeResponse(text=_xml(rows))]), retries=0)
    flights = await client.departures(airport_code="GMP")
    assert [flight.flight_id for flight in flights] == [row["flightid"] for row in rows]
    assert all(flight.scheduled_at is not None for flight in flights)


async def test_warn_mode_is_passed_from_unified_client(caplog: pytest.LogCaptureFixture) -> None:
    rows = _live("iiac_tracking_parking.json")
    session = FakeSession([FakeResponse(json_data=_json(rows))])
    client = KrairportClient(iiac_service_key="KEY", session=session, retries=0,
                             schema_drift="warn")
    with caplog.at_level(logging.WARNING, logger="krairport"):
        statuses = await client.parking_status()
    assert len(statuses) == len(rows)
    assert "IIAC StatusOfParking" in caplog.text


async def test_iiac_parking_status_raises_on_real_response_by_default() -> None:
    rows = _live("iiac_tracking_parking.json")
    client = IiacClient("KEY", session=FakeSession([FakeResponse(json_data=_json(rows))]),
                        retries=0)
    with pytest.raises(KrairportSchemaDriftError):
        await client.parking_status()


async def test_raw_items_and_raw_parking_set_are_not_checked() -> None:
    """원시 행 API는 모델 필드가 없으니 형식 변경 검사 대상이 아니다."""

    rows = [{"unknown": "x"}]
    client = IiacClient("KEY", session=FakeSession([FakeResponse(json_data=_json(rows))]),
                        retries=0)
    assert await client.raw_items("StatusOfParking", "getTrackingParking") == rows
