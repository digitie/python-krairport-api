"""IIAC 요금 설명의 엄격 해석·완결 조회와 KAC 요금 행 공개 해석."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from krairport import (
    IIAC_PARKING_FEE_PROFILES,
    KrairportClient,
    KrairportParseError,
    parse_iiac_parking_fees,
    parse_kac_parking_fee,
)
from krairport._xml import extract_items, parse_xml
from tests.conftest import AsyncFakeSession, FakeResponse

FIXTURES = Path(__file__).parent / "fixtures"
KST = timezone(timedelta(hours=9))
FEE_FIXTURE = FIXTURES / "transport_iiac_parking_fee_20260508.json"
FEE_DOCUMENT = json.loads(FEE_FIXTURE.read_text("utf-8"))
FEE_ITEMS = FEE_DOCUMENT["response"]["body"]["items"]


def _item(charid, chardesc, stamp="202605080630"):
    return {"charid": charid, "chardesc": chardesc, "datetime": stamp}


def _short(chardesc, stamp="202605080630"):
    return _item("FB00000001", chardesc, stamp)


def _long(chardesc, stamp="202605080630"):
    return _item("FB00000002", chardesc, stamp)


SHORT_MAX = _item("NF00000001", "일일 최대 24000원 적용")
LONG_MAX = _item("NF00000002", "일일 최대 9000원 적용")
LONG_UNIT = _long("01:00 초과 시 1000원 부과")


def test_transport_recorded_iiac_fee_table_parses_three_profiles():
    fees = {fee.category: fee for fee in parse_iiac_parking_fees(FEE_ITEMS)}
    assert set(fees) == {"short", "long", "reserved"}
    short, long_, reserved = fees["short"], fees["long"], fees["reserved"]
    assert (short.basic_minutes, short.basic_fee) == (30, 1200)
    assert (short.unit_minutes, short.unit_fee) == (15, 600)
    assert short.daily_max_fee == 24000
    assert short.parking_names == ("T1 단기주차장", "T2 단기주차장")
    # 기본 구간 설명이 없는 표는 첫 구간도 추가 단위로 과금된다.
    assert (long_.basic_minutes, long_.basic_fee) == (60, 1000)
    assert (long_.unit_minutes, long_.unit_fee) == (60, 1000)
    assert long_.daily_max_fee == 9000
    assert (reserved.unit_minutes, reserved.unit_fee, reserved.daily_max_fee) == (30, 1200, 12000)
    assert all(fee.updated_at == datetime(2026, 5, 8, 6, 30, tzinfo=KST) for fee in fees.values())
    assert short.charge_id == "FB00000001" and short.daily_max_charge_id == "NF00000001"
    assert [dict(item) for item in short.raw_charge_items] == FEE_ITEMS[:2]
    assert [dict(item) for item in short.raw_daily_max_items] == [FEE_ITEMS[4]]


def test_absent_profile_is_skipped_unknown_ids_ignored_and_latest_stamp_wins():
    fees = parse_iiac_parking_fees([
        _item("FB00000002", "01:00 초과 시 1,000원 부과", "202605080630"),
        _item("NF00000002", "일일 최대 9,000원 적용", "20260509070000"),
        _item("ZZ00000009", "경차 50% 감면 안내"),
    ])
    summary = [(fee.category, fee.unit_fee, fee.daily_max_fee) for fee in fees]
    assert summary == [("long", 1000, 9000)]
    assert fees[0].updated_at == datetime(2026, 5, 9, 7, 0, tzinfo=KST)


@pytest.mark.parametrize(
    "items,match",
    [
        ([LONG_UNIT], "fee or daily max"),
        ([LONG_MAX], "fee or daily max"),
        ([LONG_UNIT, _item("NF00000002", "요금 안내 확인")], "exactly one 최대"),
        ([LONG_UNIT, _item("NF00000002", "일일 최대 0원 적용")], "positive bounded"),
        ([_short("최초 00:30 에 한해 1200원 적용"), SHORT_MAX], "per-unit"),
        (
            [_short("00:15 초과 시 600원 부과"), _short("00:15 초과 시 700원 부과"), SHORT_MAX],
            "unrecognized or repeated",
        ),
        ([_short("주말 할증 없음"), SHORT_MAX], "unrecognized or repeated"),
        ([_short("15분 초과 시 600원 부과"), SHORT_MAX], "HH:MM"),
        ([_short("00:15 초과 시 600원 또는 700원"), SHORT_MAX], "exactly one won"),
        ([_short("00:15 초과 시 6,00원 부과"), SHORT_MAX], "digit grouping"),
        ([_short("00:75 초과 시 600원 부과"), SHORT_MAX], "positive HH:MM"),
        ([_long("01:00 초과 시 1000원 부과", ""), LONG_MAX], "datetime is missing or malformed"),
        ([_long("01:00 초과 시 1000원 부과", "202613080630"), LONG_MAX], "datetime is invalid"),
        ([{"charid": "FB00000002"}], "chardesc is missing"),
        ([{"chardesc": "01:00 초과 시 1000원 부과"}], "charid is missing"),
        ([_item("ZZ00000009", "안내")], "no known fee table"),
        ([], "no known fee table"),
        (["row"], "must be an object"),
        ("FB00000001", "must be a list"),
    ],
)
def test_iiac_fee_schema_drift_raises_instead_of_defaulting(items, match):
    with pytest.raises(KrairportParseError, match=match):
        parse_iiac_parking_fees(items)


def test_profiles_cover_the_three_documented_tables():
    assert {fee_id: profile[:2] for fee_id, profile in IIAC_PARKING_FEE_PROFILES.items()} == {
        "FB00000001": ("NF00000001", "short"),
        "FB00000002": ("NF00000002", "long"),
        "FB00000003": ("NF00000003", "reserved"),
    }


async def test_iiac_fee_fetch_is_complete_https_and_parsed():
    session = AsyncFakeSession([FakeResponse(json_data=FEE_DOCUMENT)])
    async with KrairportClient(iiac_service_key="fixture", session=session, retries=0) as client:
        fees = await client.iiac_parking_fees()
    assert len(fees) == 3
    call = session.calls[0]
    assert call.url == "https://apis.data.go.kr/B551177/ParkingChargeInfo/getParkingChargeInformation"
    assert call.params["type"] == "json"
    assert (call.params["pageNo"], call.params["numOfRows"]) == (1, 100)


async def test_iiac_fee_raw_set_rejects_short_page_against_total():
    document = json.loads(json.dumps(FEE_DOCUMENT))
    document["response"]["body"]["totalCount"] = 8
    session = AsyncFakeSession([FakeResponse(json_data=document)])
    async with KrairportClient(iiac_service_key="fixture", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError, match="does not match source total"):
            await client.iiac_parking_fee_raw_set()


def test_kac_fee_row_parses_like_parking_fees_with_requested_airport():
    xml = (FIXTURES / "transport_kac_parking_fee_gmp.xml").read_text("utf-8")
    rows = extract_items(parse_xml(xml))
    fee = parse_kac_parking_fee(rows[0], airport_code="gmp")
    assert fee.airport_code == "GMP" and fee.airport_name == "김포국제공항"
    assert fee.parking_name == "국내선 제1주차장"
    assert (fee.small_free_minutes, fee.small_basic_minutes, fee.small_basic_fee) == (30, 30, 1000)
    assert (fee.small_unit_minutes, fee.small_unit_fee, fee.small_daily_max_fee) == (15, 500, 20000)
    assert (fee.large_holiday_unit_fee, fee.large_holiday_daily_max_fee) == (800, 30000)
    assert fee.raw == rows[0]
    with pytest.raises(KrairportParseError, match="KAC parking fee"):
        parse_kac_parking_fee({**rows[0], "parkingBasicAccount": "-1"}, airport_code="GMP")
    with pytest.raises(KrairportParseError, match="must be an object"):
        parse_kac_parking_fee("row", airport_code="GMP")  # type: ignore[arg-type]


async def test_iiac_fee_key_rename_warns_through_shared_drift_guard_then_fails_strictly():
    from krairport import KrairportSchemaDriftWarning

    document = json.loads(json.dumps(FEE_DOCUMENT))
    for item in document["response"]["body"]["items"]:
        item["chargeDesc"] = item.pop("chardesc")
    session = AsyncFakeSession([FakeResponse(json_data=document)])
    async with KrairportClient(iiac_service_key="fixture", session=session, retries=0) as client:
        with pytest.warns(KrairportSchemaDriftWarning, match="chardesc"):
            with pytest.raises(KrairportParseError, match="chardesc is missing"):
                await client.iiac_parking_fees()


@pytest.mark.parametrize("field", ["charge_id", "description", "updated_at"])
def test_iiac_fee_drift_table_aliases_are_exactly_what_the_parser_requires(field):
    from krairport.providers._source_fields import IIAC_PARKING_FEE

    (alias,) = IIAC_PARKING_FEE.fields[field]
    rows = [{k: v for k, v in item.items() if k != alias} for item in FEE_ITEMS]
    with pytest.raises(KrairportParseError, match=alias):
        parse_iiac_parking_fees(rows)
    assert set().union(*IIAC_PARKING_FEE.fields.values()) == set(FEE_ITEMS[0])
