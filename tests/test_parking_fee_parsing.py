"""IIAC 요금 설명의 해석(필수 규칙만 엄격)·완결 조회와 KAC 요금 행 공개 해석."""

import json
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from krairport import (
    IIAC_PARKING_FEE_PROFILES,
    KrairportClient,
    KrairportParseError,
    KrairportSchemaDriftError,
    KrairportSchemaDriftWarning,
    parse_iiac_parking_fees,
    parse_kac_parking_fee,
)
from krairport._xml import extract_items, parse_xml
from tests.conftest import AsyncFakeSession, FakeResponse

FIXTURES = Path(__file__).parent / "fixtures"
LIVE = Path(__file__).parent / "data" / "live_20261202"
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


def test_live_20261202_response_parses_the_three_known_tables_and_skips_twelve_others():
    """실응답 35행(FB/NF 01~15). 단기·장기·예약 3표만 해석하고 나머지 id는 설명을 보지 않는다."""
    rows = json.loads((LIVE / "iiac_parking_charge_info.json").read_text("utf-8"))
    assert len(rows) == 35
    assert {key for row in rows for key in row} == {"charid", "chardesc", "datetime"}
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # 알려진 표에는 건너뛸 설명이 없다
        fees = {fee.category: fee for fee in parse_iiac_parking_fees(rows)}
    assert {k: (f.basic_minutes, f.basic_fee, f.unit_minutes, f.unit_fee, f.daily_max_fee)
            for k, f in fees.items()} == {
        "short": (30, 1200, 15, 600, 24000),
        "long": (60, 1000, 60, 1000, 9000),
        "reserved": (30, 1200, 30, 1200, 12000),
    }
    assert all(f.updated_at == datetime(2026, 12, 2, 6, 30, tzinfo=KST) for f in fees.values())
    assert all(f.skipped_descriptions == 0 for f in fees.values())


def test_absent_profile_is_skipped_unknown_ids_ignored_and_latest_stamp_wins():
    fees = parse_iiac_parking_fees([
        _item("FB00000002", "01:00 초과 시 1,000원 부과", "202605080630"),
        _item("NF00000002", "일일 최대 9,000원 적용", "20260509070000"),
        _item("ZZ00000009", "경차 50% 감면 안내"),
        {"charid": "FB00000011"},  # 모르는 id는 chardesc를 요구하기 전에 건너뛴다
        {"chardesc": "charid 없는 안내"},
    ])
    summary = [(fee.category, fee.unit_fee, fee.daily_max_fee) for fee in fees]
    assert summary == [("long", 1000, 9000)]
    assert fees[0].updated_at == datetime(2026, 5, 9, 7, 0, tzinfo=KST)


@pytest.mark.parametrize(
    "stamp,expected",
    [
        ("202612020630", datetime(2026, 12, 2, 6, 30, tzinfo=KST)),
        ("20261202063000", datetime(2026, 12, 2, 6, 30, tzinfo=KST)),
        ("20261202063015.000", datetime(2026, 12, 2, 6, 30, 15, tzinfo=KST)),
        ("20261202063000000", datetime(2026, 12, 2, 6, 30, tzinfo=KST)),
        ("2026-12-02 06:30", datetime(2026, 12, 2, 6, 30, tzinfo=KST)),
        ("2026-12-02 06:30:45", datetime(2026, 12, 2, 6, 30, 45, tzinfo=KST)),
    ],
)
def test_datetime_forms_are_normalized_to_the_first_12_or_14_digits(stamp, expected):
    fees = parse_iiac_parking_fees(
        [_long("01:00 초과 시 1000원 부과", stamp), _item("NF00000002", "최대 9000원", stamp)]
    )
    assert fees[0].updated_at == expected


def test_extra_or_unrecognized_lines_in_known_tables_are_skipped_counted_and_warned(caplog):
    with pytest.warns(KrairportSchemaDriftWarning, match="4행"):
        fees = parse_iiac_parking_fees([
            _short("최초 00:30 에 한해 1200원 적용"),
            _short("00:15 초과 시 600원 부과"),
            _short("00:15 초과 시 700원 부과"),  # 중복 추가 단위 — 첫 행이 이긴다
            _short("주말 할증 없음"),
            SHORT_MAX,
            _item("NF00000001", "일일 최대 30000원 적용"),  # 여분의 최대 행
            _short("00:10 초과 시 100원", "bad-stamp"),  # 시각이 깨져도 행 해석은 무관
        ])
    fee = fees[0]
    assert (fee.basic_fee, fee.unit_fee, fee.daily_max_fee) == (1200, 600, 24000)
    assert fee.skipped_descriptions == 4
    assert "건너뛰었다" in caplog.text


@pytest.mark.parametrize(
    "items,match",
    [
        ([LONG_UNIT], "fee or daily max"),
        ([LONG_MAX], "fee or daily max"),
        ([LONG_UNIT, _item("NF00000002", "요금 안내 확인")], "lacks its daily max"),
        ([LONG_UNIT, _item("NF00000002", "일일 최대 0원 적용")], "daily max: .*positive bounded"),
        ([_short("최초 00:30 에 한해 1200원 적용"), SHORT_MAX], "per-unit"),
        ([_short("15분 초과 시 600원 부과"), SHORT_MAX], "per-unit charge: .*HH:MM"),
        ([_short("00:15 초과 시 600원 또는 700원"), SHORT_MAX], "exactly one won"),
        ([_short("00:15 초과 시 6,00원 부과"), SHORT_MAX], "digit grouping"),
        ([_short("00:75 초과 시 600원 부과"), SHORT_MAX], "positive HH:MM"),
        ([_short("00:15 초과 시 0원 부과"), SHORT_MAX], "positive bounded"),
        # 기본 설명이 있는데 해석되지 않으면 추가 단위로 대체하지 않는다(과소 청구 방지).
        ([_short("최초 30분 1200원"), _short("00:15 초과 시 600원"), SHORT_MAX], "base charge"),
        ([_long("01:00 초과 시 1000원", ""), _item("NF00000002", "최대 9000원", "x")],
         "no valid datetime"),
        ([_long("01:00 초과 시 1000원", "202613080630"), _item("NF00000002", "최대 9000원", "")],
         "no valid datetime"),
        ([{"charid": "FB00000002"}, LONG_MAX], "per-unit"),
        ([{"chardesc": "01:00 초과 시 1000원 부과"}], "no known fee table"),
        ([_item("ZZ00000009", "안내")], "no known fee table"),
        ([], "no known fee table"),
        (["row"], "must be an object"),
        ("FB00000001", "must be a list"),
    ],
)
def test_iiac_fee_fails_only_when_a_required_rule_is_missing(items, match):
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


async def test_iiac_fee_key_rename_is_schema_drift_on_the_raw_set_path():
    """transport가 쓰는 원시 집합 경로에서도 검증된 표의 키가 사라지면 형식 변경 오류다."""
    document = json.loads(json.dumps(FEE_DOCUMENT))
    for item in document["response"]["body"]["items"]:
        item["chargeDesc"] = item.pop("chardesc")
    session = AsyncFakeSession([FakeResponse(json_data=document)])
    async with KrairportClient(iiac_service_key="fixture", session=session, retries=0) as client:
        with pytest.raises(KrairportSchemaDriftError, match="chardesc"):
            await client.iiac_parking_fee_raw_set()


@pytest.mark.parametrize("field", ["charge_id", "description", "updated_at"])
def test_iiac_fee_drift_table_aliases_are_exactly_what_the_parser_requires(field):
    from krairport.providers._source_fields import IIAC_PARKING_FEE

    assert IIAC_PARKING_FEE.is_verified(field)
    (alias,) = IIAC_PARKING_FEE.fields[field]
    rows = [{k: v for k, v in item.items() if k != alias} for item in FEE_ITEMS]
    with pytest.raises(KrairportParseError):
        parse_iiac_parking_fees(rows)
    assert set().union(*IIAC_PARKING_FEE.fields.values()) == set(FEE_ITEMS[0])
    live = json.loads((LIVE / "iiac_parking_charge_info.json").read_text("utf-8"))
    assert {key for row in live for key in row} == set().union(*IIAC_PARKING_FEE.fields.values())
