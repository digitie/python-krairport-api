"""원천 형식 변경(schema drift)을 조용히 None으로 넘기지 않는지 확인한다."""

from __future__ import annotations

import ast
import json
import logging
import warnings
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest

from krairport import (
    KrairportClient,
    KrairportParseError,
    KrairportSchemaDriftError,
    KrairportSchemaDriftWarning,
)
from krairport._drift import SourceFields, check_schema_drift
from krairport.providers import IiacClient, KacClient
from krairport.providers import _source_fields as sf
from tests.conftest import FakeResponse, FakeSession

LIVE = Path(__file__).parent / "data" / "live_20261202"
SRC = Path(__file__).parents[1] / "src" / "krairport" / "providers"
SPEC = SourceFields(
    endpoint="test-op",
    fields={"name": ("nm", "name"), "count": ("cnt",), "memo": ("memo",)},
    known_keys=frozenset({"extra"}),
    unverified=frozenset({"memo"}),
)

#: 표 → (파서 모듈, 그 표의 행을 모델로 만드는 builder)
BUILDERS: dict[str, tuple[str, str]] = {
    "KAC_FLIGHT": ("kac", "_build_flight"),
    "KAC_PARKING_STATUS": ("kac", "_build_parking_status"),
    "KAC_PARKING_FEE": ("kac", "_build_parking_fee"),
    "KAC_AIRCRAFT": ("kac", "_build_aircraft_assignment"),
    "KAC_FLIGHT_SCHEDULE": ("kac", "_build_flight_schedule"),
    "KAC_FACILITY": ("kac", "_build_airport_facility"),
    "KAC_BUS": ("kac", "_build_bus_route"),
    "KAC_JEJU_TAXI": ("kac", "_build_taxi_status"),
    "IIAC_FLIGHT": ("iiac", "_build_flight"),
    "IIAC_FLIGHT_STATUS": ("iiac", "_build_status_flight"),
    "IIAC_PARKING_STATUS": ("iiac", "_build_parking_status"),
    "IIAC_ARRIVAL_CONGESTION": ("iiac", "_build_arrival_congestion"),
    "IIAC_PASSENGER_FORECAST": ("iiac", "_build_passenger_forecast"),
    "IIAC_TAXI": ("iiac", "_build_taxi_status"),
    "IIAC_BUS": ("iiac", "_build_bus_route"),
    "IIAC_WORLD_WEATHER": ("iiac", "_build_world_weather"),
    "IIAC_FLIGHT_SCHEDULE": ("iiac", "_build_flight_schedule"),
    "IIAC_SERVICE_DESTINATION": ("iiac", "_build_service_destination"),
    "IIAC_FACILITY": ("iiac", "_build_facility"),
}
#: 모델 builder가 아니라 `krairport.parking`의 엄격 parser가 읽는 표.
#: alias 대응은 그 parser가 각 alias 없이는
#: 거부하는지로 확인한다(`tests/test_parking_fee_parsing.py`).
PARSER_SPECS = {"IIAC_PARKING_FEE"}
#: 모델로 만들지 않고 원시 행을 돌려주는 메서드(형식 변경 검사 대상 아님).
RAW_METHODS = {
    "raw_items", "parking_raw_set", "parking_fee_raw_set", "flight_status_detail_raw_items",
}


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


# --- 파서 소스 읽기(ast) ----------------------------------------------------------------------


def _module(name: str) -> ast.Module:
    return ast.parse((SRC / f"{name}.py").read_text(encoding="utf-8"))


def _function(module: ast.Module, name: str) -> ast.FunctionDef:
    for node in module.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(name)


def _read_keys(node: ast.AST) -> set[str]:
    """`first_value(row, "a", "b")`와 `row.get("a")`가 읽는 원천 키."""

    keys: set[str] = set()
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        args: list[ast.expr] = []
        if isinstance(func, ast.Name) and func.id == "first_value":
            args = call.args[1:]
        elif (
            isinstance(func, ast.Attribute) and func.attr == "get"
            and isinstance(func.value, ast.Name) and func.value.id == "row"
        ):
            args = call.args[:1]
        keys.update(
            arg.value for arg in args
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
        )
    return keys


def _field_keys(function: ast.FunctionDef) -> dict[str, set[str]]:
    """모델 생성자 keyword마다 읽는 원천 키. 지역 변수는 그 변수의 대입을 따라간다."""

    assigns: dict[str, list[ast.expr]] = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigns.setdefault(target.id, []).append(node.value)

    def resolve(expr: ast.AST, seen: set[str]) -> set[str]:
        keys = _read_keys(expr)
        for name in ast.walk(expr):
            if isinstance(name, ast.Name) and name.id in assigns and name.id not in seen:
                seen.add(name.id)
                for value in assigns[name.id]:
                    keys |= resolve(value, seen)
        return keys

    calls = [node for node in ast.walk(function) if isinstance(node, ast.Call)]
    model_call = max(calls, key=lambda call: len(call.keywords))
    return {
        keyword.arg: resolve(keyword.value, set())
        for keyword in model_call.keywords
        if keyword.arg is not None
    }


@pytest.mark.parametrize("spec_name", sorted(BUILDERS))
def test_table_aliases_equal_the_parser_aliases(spec_name: str) -> None:
    """표와 파서가 따로 놀면 검사가 무의미하다.

    필드마다 파서가 읽는 키와 표의 alias가 같아야 한다.
    """

    spec: SourceFields = getattr(sf, spec_name)
    module, builder = BUILDERS[spec_name]
    function = _function(_module(module), builder)
    parser = _field_keys(function)
    for field, aliases in spec.fields.items():
        assert field in parser, (spec_name, field)
        assert parser[field] == set(aliases), (spec_name, field, parser[field])
    # 파서가 읽는 모든 키는 표의 alias 또는 known_keys에 있어야 한다(처음 보는 키 오보 방지).
    known = spec.known_keys.union(*spec.fields.values())
    assert _read_keys(function) <= known, (spec_name, _read_keys(function) - known)


def test_every_spec_is_mapped_to_a_builder() -> None:
    specs = {name for name, value in vars(sf).items() if isinstance(value, SourceFields)}
    assert specs == set(BUILDERS) | PARSER_SPECS


@pytest.mark.parametrize(("module", "cls"), [("kac", "KacClient"), ("iiac", "IiacClient")])
def test_every_model_method_checks_a_spec(module: str, cls: str) -> None:
    tree = _module(module)
    klass = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    methods = [
        node for node in klass.body
        if isinstance(node, ast.AsyncFunctionDef)
        and not node.name.startswith("_") and node.name not in RAW_METHODS
        and node.name != "aclose"
    ]
    assert methods
    bodies = {
        node.name: node for node in klass.body
        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
    }

    def self_calls(node: ast.AST) -> set[str]:
        return {
            call.func.attr for call in ast.walk(node)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name) and call.func.value.id == "self"
        }

    def checks(name: str, seen: set[str]) -> bool:
        # 직접 또는 같은 클래스의 다른 메서드를 거쳐 검사하면 된다(하루 전체 조회 → 방향 읽기).
        calls = self_calls(bodies[name])
        if calls & {"_checked", "_rows"} or "check_schema_drift" in {
            call.func.id for call in ast.walk(bodies[name])
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        }:
            return True
        seen.add(name)
        return any(checks(c, seen) for c in calls if c in bodies and c not in seen)

    for method in methods:
        assert checks(method.name, set()), (cls, method.name)


# --- 판정 규칙 --------------------------------------------------------------------------------


def test_empty_response_and_empty_values_are_not_drift() -> None:
    check_schema_drift([], SPEC)
    check_schema_drift([{"nm": "", "cnt": None, "memo": ""}], SPEC)


def test_sparse_field_missing_only_in_some_rows_is_not_drift() -> None:
    check_schema_drift([{"nm": "a", "cnt": "1", "memo": "m"}, {"name": "b"}], SPEC)


def test_verified_field_missing_from_every_row_raises_and_logs_names_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rows = [{"name": "비밀값", "count_v2": "7", "extra": "x"}, {"name": "b", "count_v2": "8"}]
    with caplog.at_level(logging.WARNING, logger="krairport"):
        with pytest.raises(KrairportSchemaDriftError) as caught:
            check_schema_drift(rows, SPEC)
    error = caught.value
    assert isinstance(error, KrairportParseError)
    assert error.endpoint == "test-op"
    assert error.missing_fields == {"count": ("cnt",), "memo": ("memo",)}
    assert error.unverified_fields == ("memo",)
    assert error.unexpected_keys == ("count_v2",)
    message = str(error)
    assert "count(cnt)" in message and "memo(memo)[미검증]" in message
    assert "비밀값" not in message and "7" not in message
    assert "count(cnt)" in caplog.text and "비밀값" not in caplog.text


def test_unverified_field_alone_only_warns_even_in_raise_mode(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="krairport"):
        with pytest.warns(KrairportSchemaDriftWarning, match=r"memo\(memo\)\[미검증\]"):
            check_schema_drift([{"nm": "a", "cnt": "1"}], SPEC, "raise")
    assert "memo(memo)" in caplog.text


def test_warn_mode_warns_and_logs_instead_of_raising(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="krairport"):
        with pytest.warns(KrairportSchemaDriftWarning, match=r"count\(cnt\)"):
            check_schema_drift([{"nm": "a", "memo": "m"}], SPEC, "warn")
    assert "count(cnt)" in caplog.text


def test_unexpected_keys_are_capped() -> None:
    rows = [{"nm": "a", "memo": "m", **{f"k{i:02d}": i for i in range(30)}}]
    with pytest.raises(KrairportSchemaDriftError) as caught:
        check_schema_drift(rows, SPEC)
    assert len(caught.value.unexpected_keys) == 10


def test_invalid_mode_is_rejected_even_with_injected_clients() -> None:
    with pytest.raises(ValueError):
        KacClient("KEY", schema_drift="ignore")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        IiacClient("KEY", schema_drift="ignore")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        KrairportClient(
            kac_client=KacClient("KEY"), iiac_client=IiacClient("KEY"),
            schema_drift="off",  # type: ignore[arg-type]
        )


# --- 실응답 표본 ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["kac_flight_status_depart_gmp.json", "kac_flight_status_arrival_cju.json"]
)
def test_live_kac_flight_rows_match_current_table(name: str) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        check_schema_drift(_live(name), sf.KAC_FLIGHT)


def test_observed_kac_codeshare_fixture_matches_current_table() -> None:
    path = Path(__file__).parent / "fixtures" / "kac_gmp_codeshare_20261025.json"
    check_schema_drift(json.loads(path.read_text(encoding="utf-8")), sf.KAC_FLIGHT)


def test_live_kac_parking_rows_match_current_table() -> None:
    check_schema_drift(_live("kac_parking_realtime_gmp.json"), sf.KAC_PARKING_STATUS)


@pytest.mark.parametrize(
    "path",
    [
        LIVE / "iiac_tracking_parking.json",
        Path(__file__).parent / "fixtures" / "iiac_parking_fractional_timestamp.json",
    ],
)
def test_live_iiac_parking_rows_match_current_table(path: Path) -> None:
    check_schema_drift(json.loads(path.read_text(encoding="utf-8")), sf.IIAC_PARKING_STATUS)


async def test_live_iiac_parking_rows_parse_real_counts() -> None:
    """실응답은 floor(이름)·parking(점유)·parkingarea(면수)다. 예전 파서는 둘 다 None이었다."""

    rows = _live("iiac_tracking_parking.json")
    client = IiacClient("KEY", session=FakeSession([FakeResponse(json_data=_json(rows))]),
                        retries=0)
    statuses = await client.parking_status()
    assert [s.parking_area for s in statuses] == [row["floor"] for row in rows]
    assert [s.occupied for s in statuses] == [int(row["parking"]) for row in rows]
    assert [s.capacity for s in statuses] == [int(row["parkingarea"]) for row in rows]
    assert all(s.updated_at is not None for s in statuses)


async def test_renamed_kac_flight_key_fails_the_call_instead_of_returning_none() -> None:
    rows = [
        {("schdDt" if key == "scheduledatetime" else key): value for key, value in row.items()}
        for row in _live("kac_flight_status_depart_gmp.json")
    ]
    client = KacClient("KEY", session=FakeSession([FakeResponse(text=_xml(rows))]), retries=0)
    with pytest.raises(KrairportSchemaDriftError) as caught:
        await client.departures(airport_code="GMP")
    assert "scheduled_at" in caught.value.missing_fields
    assert caught.value.unexpected_keys == ("schdDt",)


async def test_live_kac_flight_rows_parse_through_client() -> None:
    rows = _live("kac_flight_status_depart_gmp.json")
    client = KacClient("KEY", session=FakeSession([FakeResponse(text=_xml(rows))]), retries=0)
    flights = await client.departures(airport_code="GMP")
    assert [flight.flight_id for flight in flights] == [row["flightid"] for row in rows]
    assert [flight.flight_unique_id for flight in flights] == [row["fid"] for row in rows]
    assert all(flight.line_type == "국내" for flight in flights)


async def test_warn_mode_is_passed_from_unified_client() -> None:
    rows = [{key: value for key, value in row.items() if key != "parking"}
            for row in _live("iiac_tracking_parking.json")]
    session = FakeSession([FakeResponse(json_data=_json(rows))])
    client = KrairportClient(iiac_service_key="KEY", session=session, retries=0,
                             schema_drift="warn")
    with pytest.warns(KrairportSchemaDriftWarning, match="occupied"):
        statuses = await client.parking_status()
    assert len(statuses) == len(rows)


async def test_parking_fee_amount_fields_are_unverified_and_only_warn() -> None:
    xml = _xml([{"parkingParkingName": "국내선 주차장", "siteName": "김포국제공항"}])
    client = KacClient("KEY", session=FakeSession([FakeResponse(text=xml)]), retries=0)
    pattern = r"small_basic_fee\(parkingBasicAccount\)\[미검증\]"
    with pytest.warns(KrairportSchemaDriftWarning, match=pattern):
        fees = await client.parking_fees(airport_code="GMP")
    assert fees[0].parking_name == "국내선 주차장"


async def test_parking_fee_identity_rename_raises() -> None:
    xml = _xml([{"parkingLotName": "국내선 주차장", "parkingBasicM": "30"}])
    client = KacClient("KEY", session=FakeSession([FakeResponse(text=xml)]), retries=0)
    with pytest.raises(KrairportSchemaDriftError, match="parking_name"):
        await client.parking_fees(airport_code="GMP")


async def test_raw_items_are_not_checked() -> None:
    rows = [{"unknown": "x"}]
    client = IiacClient("KEY", session=FakeSession([FakeResponse(json_data=_json(rows))]),
                        retries=0)
    assert await client.raw_items("StatusOfParking", "getTrackingParking") == rows


# --- IIAC 하루 출도착(flight_status) -----------------------------------------------------------

_IIAC_DAY = Path(__file__).parent / "fixtures" / "iiac_icn_flights_20261202.json"


def _iiac_day() -> dict[str, Any]:
    recorded: dict[str, Any] = json.loads(_IIAC_DAY.read_text(encoding="utf-8"))
    return recorded


def _iiac_page(rows: list[dict[str, Any]]) -> FakeResponse:
    return FakeResponse(json_data={"response": {
        "header": {"resultCode": "00"},
        "body": {"items": rows, "pageNo": 1, "numOfRows": 1000, "totalCount": len(rows)},
    }})


@pytest.mark.parametrize("direction", ["departure", "arrival"])
def test_live_iiac_flight_status_rows_match_the_verified_table(direction: str) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        check_schema_drift(_iiac_day()[direction], sf.IIAC_FLIGHT_STATUS)
    assert sf.IIAC_FLIGHT_STATUS.verified and not sf.IIAC_FLIGHT_STATUS.unverified


async def test_renamed_iiac_flight_status_key_fails_the_day_not_just_rows() -> None:
    """키 이름이 바뀌면 모든 행이 '편명 없음'으로 버려지는 대신 형식 변경 오류다."""

    recorded = _iiac_day()
    rows = [{("flightID" if k == "flightId" else k): v for k, v in row.items()}
            for row in recorded["departure"]]
    client = IiacClient("KEY", session=FakeSession([_iiac_page(rows)]), retries=0)
    with pytest.raises(KrairportSchemaDriftError) as caught:
        await client.flight_status_report(searchday="20261202")
    assert caught.value.missing_fields == {"flight_id": ("flightId",)}


async def test_iiac_flight_status_warn_mode_keeps_going() -> None:
    recorded = _iiac_day()
    rows = [{k: v for k, v in row.items() if k != "gatenumber"} for row in recorded["departure"]]
    session = FakeSession([_iiac_page(rows), _iiac_page(recorded["arrival"])])
    async with KrairportClient(iiac_service_key="KEY", session=session, retries=0,
                               schema_drift="warn") as client:
        with pytest.warns(KrairportSchemaDriftWarning):
            report = await client.flight_status_report(airport_code="ICN", searchday="20261202")
    assert len(report.flights) == len(recorded["departure"]) + len(recorded["arrival"])
