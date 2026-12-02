"""주차 현황 한 행의 엄격 해석(주차장 식별·수치·KST 시각)과 transport 기록 원문 재생."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from krairport import (
    KAC_PARKING_NAME_ALIASES,
    PARKING_SOURCE_URLS,
    KrairportParseError,
    parse_parking_capacity,
    parse_parking_lot,
    parse_parking_observation,
)
from krairport._xml import extract_items, parse_xml

FIXTURES = Path(__file__).parent / "fixtures"
KST = timezone(timedelta(hours=9))


def _kac_observed_rows():
    return json.loads((FIXTURES / "kac_parking_realtime_observed.json").read_text("utf-8"))["items"]


def _iiac_observed_rows():
    return json.loads((FIXTURES / "iiac_parking_fractional_timestamp.json").read_text("utf-8"))


def test_all_25_observed_kac_rows_resolve_airport_and_canonical_lot_name():
    rows = _kac_observed_rows()
    parsed = [parse_parking_observation(row, provider="kac") for row in rows]
    assert len(parsed) == 25
    assert {item.lot.airport_code for item in parsed} == {
        "GMP", "PUS", "CJU", "TAE", "KWJ", "RSU", "USN", "KUV", "WJU", "CJJ", "MWX", "HIN", "YNY",
    }
    names = {(item.lot.airport_code, item.lot.canonical_parking_name) for item in parsed}
    # 실시간 원천의 줄인 명칭을 요금 원천 공식 명칭으로 맞춘다(transport가 쓰던 표와 같다).
    assert {
        ("GMP", "국제선 지하주차장"), ("GMP", "화물청사주차장"), ("PUS", "P3 여객(화물)주차장"),
        ("CJU", "P1 주차장"), ("CJU", "P2 장기주차장"), ("CJU", "화물터미널주차장"),
        ("GMP", "국내선 제1주차장"), ("CJJ", "여객 제4주차장"),
    } <= names
    for item, row in zip(parsed, rows, strict=True):
        assert item.lot.parking_name == row["parkingAirportCodeName"]
        assert item.lot.airport_name_korean == row["aprKor"]
        assert item.lot.airport_name_english == row["aprEng"]
        assert item.lot.terminal is None and item.lot.category is None
        assert item.total_spaces == int(row["parkingFullSpace"])
        assert item.occupied_spaces == int(row["parkingIstay"])
        assert item.observed_at == datetime(2026, 11, 13, 20, 32, 3, tzinfo=KST)
        assert item.raw == row
    # 점유 0은 0이다(누락 대체값이 아니다).
    assert next(i for i in parsed if i.lot.airport_code == "MWX").occupied_spaces == 0


def test_transport_recorded_kac_xml_rows_parse_with_seconds_and_aliases():
    xml = (FIXTURES / "transport_kac_parking_rt_20260425.xml").read_text("utf-8")
    rows = extract_items(parse_xml(xml))
    parsed = [parse_parking_observation(row, provider="kac") for row in rows]
    assert [(p.lot.airport_code, p.lot.canonical_parking_name) for p in parsed] == [
        ("GMP", "국제선 지하주차장"), ("PUS", "P3 여객(화물)주차장"), ("CJU", "P1 주차장"),
    ]
    assert parsed[1].total_spaces == 878 and parsed[1].occupied_spaces == 809
    assert all(p.observed_at == datetime(2026, 4, 25, 9, 20, 3, tzinfo=KST) for p in parsed)


def test_all_19_observed_iiac_rows_classify_terminal_and_category():
    rows = _iiac_observed_rows()
    parsed = [parse_parking_observation(row, provider="iiac") for row in rows]
    by_name = {p.lot.parking_name: p.lot for p in parsed}
    assert len(by_name) == 19
    assert all(p.lot.airport_code == "ICN" for p in parsed)
    assert all(p.lot.airport_name_korean == "인천국제공항" for p in parsed)
    assert all(p.lot.airport_name_english == "Incheon International Airport" for p in parsed)
    expected = {
        "T1 단기주차장지하1층": ("T1", "short"),
        "T1 장기 P1 주차타워": ("T1", "long"),
        "T1 P5 예약주차장": ("T1", "reserved"),
        "T2 단기주차장지하M층": ("T2", "short"),
        "T2 예약 주차장": ("T2", "reserved"),
        "T2 P1 장기주차타워": ("T2", "long"),
    }
    for name, (terminal, category) in expected.items():
        assert (by_name[name].terminal, by_name[name].category) == (terminal, category)
    assert all(lot.canonical_parking_name == lot.parking_name for lot in by_name.values())


def test_transport_recorded_iiac_envelope_rows_parse():
    document = json.loads((FIXTURES / "transport_iiac_parking_20260425.json").read_text("utf-8"))
    rows = document["response"]["body"]["items"]["item"]
    parsed = [parse_parking_observation(row, provider="iiac") for row in rows]
    summary = [(p.lot.terminal, p.lot.category, p.total_spaces, p.occupied_spaces) for p in parsed]
    assert summary == [
        ("T1", "short", 640, 575), ("T2", "long", 910, 832),
    ]
    assert parsed[0].observed_at == datetime(2026, 4, 25, 9, 20, tzinfo=KST)


KAC = _kac_observed_rows()[0]
IIAC = _iiac_observed_rows()[0]


@pytest.mark.parametrize(
    "provider,raw,match",
    [
        ("kac", {**KAC, "aprKor": None}, "KAC airport name is missing"),
        ("kac", {**KAC, "aprKor": "  "}, "KAC airport name is missing"),
        ("kac", {**KAC, "aprKor": "포항공항"}, "not a known KAC airport"),
        ("kac", {**KAC, "aprKor": "인천국제공항"}, "not a known KAC airport"),
        ("kac", {**KAC, "aprEng": "GIMHAE INTERNATIONAL AIRPORT"}, "disagree"),
        ("kac", {**KAC, "aprEng": ""}, "english name is malformed"),
        ("kac", {**KAC, "parkingAirportCodeName": ""}, "KAC lot name is missing"),
        ("iiac", {**IIAC, "floor": None}, "IIAC lot name is missing"),
        ("iiac", {**IIAC, "floor": "단기주차장"}, "T1/T2 terminal"),
        ("iiac", {**IIAC, "floor": "T12 단기주차장"}, "T1/T2 terminal"),
        ("iiac", {**IIAC, "floor": "T1 P9 주차장"}, "no known lot category"),
        ("kac", "not-a-row", "must be an object"),
    ],
)
def test_lot_identity_is_strict_without_fallback_names(provider, raw, match):
    with pytest.raises(KrairportParseError, match=match):
        parse_parking_lot(raw, provider=provider)


def test_unknown_airport_is_a_distinct_parse_error_for_range_filtering():
    from krairport import KrairportUnknownAirportError

    with pytest.raises(KrairportUnknownAirportError):
        parse_parking_lot({**KAC, "aprKor": "포항공항"}, provider="kac")
    # 공항 이름 키가 없으면(형식 변경) 미지 공항이 아니다 — 범위 필터가 건너뛰면 안 된다.
    with pytest.raises(KrairportParseError) as missing:
        parse_parking_lot({k: v for k, v in KAC.items() if k != "aprKor"}, provider="kac")
    assert not isinstance(missing.value, KrairportUnknownAirportError)


def test_missing_english_name_is_allowed_and_whitespace_is_normalized():
    lot = parse_parking_lot(
        {k: v for k, v in KAC.items() if k != "aprEng"}
        | {"parkingAirportCodeName": " 국제선   지하 "},
        provider="kac",
    )
    assert lot.airport_name_english is None
    assert lot.parking_name == "국제선 지하" and lot.canonical_parking_name == "국제선 지하주차장"


@pytest.mark.parametrize(
    "provider,raw",
    [
        ("kac", {**KAC, "parkingFullSpace": ""}),
        ("kac", {**KAC, "parkingIstay": "1,234"}),
        ("kac", {**KAC, "parkingGettime": None}),
        ("iiac", {**IIAC, "parking": "12.0"}),
        ("iiac", {**IIAC, "datetm": ""}),
    ],
)
def test_observation_never_defaults_counts_or_clock(provider, raw):
    with pytest.raises(KrairportParseError):
        parse_parking_observation(raw, provider=provider)


def test_capacity_only_parse_detects_reported_zero_and_rejects_unparsable():
    assert parse_parking_capacity({**KAC, "parkingFullSpace": "0"}, provider="kac") == 0
    assert parse_parking_capacity(IIAC, provider="iiac") == int(IIAC["parkingarea"])
    for bad in ("-", "N/A", None):
        with pytest.raises(KrairportParseError):
            parse_parking_capacity({**KAC, "parkingFullSpace": bad}, provider="kac")
    with pytest.raises(KrairportParseError, match="must be an object"):
        parse_parking_capacity([], provider="iiac")


def test_alias_table_and_source_urls_are_public_and_https_for_data_go_kr():
    assert KAC_PARKING_NAME_ALIASES["GMP"]["국제선 지하"] == "국제선 지하주차장"
    assert PARKING_SOURCE_URLS["kac_parking"] == (
        "https://apis.data.go.kr/B551178/parking-realtime-status/info"
    )
    assert PARKING_SOURCE_URLS["iiac_parking"].startswith("https://apis.data.go.kr/B551177/")
    assert PARKING_SOURCE_URLS["iiac_parking_fee"] == (
        "https://apis.data.go.kr/B551177/ParkingChargeInfo/getParkingChargeInformation"
    )
    # KAC 요금은 openapi.airport.co.kr가 http만 응답한다(#6). data.go.kr가 아니다.
    assert PARKING_SOURCE_URLS["kac_parking_fee"] == (
        "http://openapi.airport.co.kr/service/rest/AirportParkingFee/parkingfee"
    )


def test_live_20261202_rows_parse_strictly_for_both_providers():
    live = Path(__file__).parent / "data" / "live_20261202"
    iiac = json.loads((live / "iiac_tracking_parking.json").read_text("utf-8"))
    kac = json.loads((live / "kac_parking_realtime_gmp.json").read_text("utf-8"))
    for row in iiac:
        parsed = parse_parking_observation(row, provider="iiac")
        assert parsed.lot.parking_name == row["floor"] and parsed.lot.terminal == "T1"
        assert (parsed.total_spaces, parsed.occupied_spaces) == (
            int(row["parkingarea"]), int(row["parking"]),
        )
    for row in kac:
        parsed = parse_parking_observation(row, provider="kac")
        assert parsed.lot.airport_code == "GMP"
        assert (parsed.total_spaces, parsed.occupied_spaces) == (
            int(row["parkingFullSpace"]), int(row["parkingIstay"]),
        )
