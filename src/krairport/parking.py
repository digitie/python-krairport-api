"""수집 승인용 주차장·요금 원문 엄격 해석. 기존 느슨한 status API와 분리한다."""

from __future__ import annotations

import logging
import re
import warnings
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from krairport._time import parse_kst_datetime
from krairport.enums import Provider, normalize_provider
from krairport.exceptions import (
    KrairportParseError,
    KrairportSchemaDriftWarning,
    KrairportUnknownAirportError,
)
from krairport.models import (
    IiacParkingFee,
    ParkingFee,
    ParkingLotCategory,
    ParkingLotRef,
    ParkingObservation,
    ParkingSnapshotValues,
)
from krairport.types import ProviderLike

_logger = logging.getLogger("krairport")


def _count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise KrairportParseError("parking count must be a nonnegative integer")
    if isinstance(value, int) and not 0 <= value <= 999999999:
        raise KrairportParseError("parking count must be a bounded nonnegative integer")
    text = str(value).strip()
    if not 1 <= len(text) <= 9 or not text.isascii() or not text.isdigit():
        raise KrairportParseError("parking count must be a bounded nonnegative integer")
    return int(text)


def parse_parking_snapshot_values(
    raw: Mapping[str, Any],
    *,
    provider: ProviderLike,
) -> ParkingSnapshotValues:
    """기관 원문의 현황 숫자와 실제 KST 시각을 반환한다. 원문은 오류에 포함하지 않는다."""
    if not isinstance(raw, Mapping):
        raise KrairportParseError("parking observation must be an object")
    selected = normalize_provider(provider)
    if selected is Provider.KAC:
        capacity = _count(raw.get("parkingFullSpace"))
        occupied = _count(raw.get("parkingIstay"))
        day, clock = raw.get("parkingGetdate"), raw.get("parkingGettime")
        if (
            not isinstance(day, str)
            or not isinstance(clock, str)
            or re.fullmatch(r"(?:[0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2})", day.strip()) is None
            or re.fullmatch(r"(?:[0-9]{6}|[0-9]{2}:[0-9]{2}:[0-9]{2})", clock.strip()) is None
        ):
            raise KrairportParseError("parking KAC observation timestamp is malformed")
        text = day.strip().replace("-", "") + clock.strip().replace(":", "")
    else:
        capacity = _count(raw.get("parkingarea"))
        occupied = _count(raw.get("parking"))
        value = raw.get("datetm")
        # 실제 IIAC의 0 밀리초 표기만 허용한다. 공통 파서가 버리는 비영 소수부는 거부한다.
        if (
            not isinstance(value, str)
            or re.fullmatch(
                r"(?:[0-9]{12}|[0-9]{14}(?:\.000)?|[0-9]{4}-[0-9]{2}-[0-9]{2} "
                r"[0-9]{2}:[0-9]{2}(?::[0-9]{2})?)",
                value.strip(),
            )
            is None
        ):
            raise KrairportParseError("parking IIAC observation timestamp is malformed")
        text = value.strip()
    try:
        observed_at = parse_kst_datetime(text, require_time=True)
    except (TypeError, ValueError, OverflowError):
        raise KrairportParseError("parking observation timestamp is invalid") from None
    if observed_at is None:
        raise KrairportParseError("parking observation timestamp is missing")
    return ParkingSnapshotValues(
        total_spaces=capacity, occupied_spaces=occupied, observed_at=observed_at
    )


# --- 주차장 식별(명칭·공항·터미널·종류) -----------------------------------------------------

#: KAC 실시간 현황 명칭 → 같은 기관 요금 원천(`AirportParkingFee`)의 공식 명칭.
#: 실시간 원천만 줄여 쓴다.
#: 공백 정규화 뒤의 명칭으로 찾는다. 표에 없는 명칭은 그대로가 공식 명칭이다.
KAC_PARKING_NAME_ALIASES: Mapping[str, Mapping[str, str]] = {
    "CJU": {
        "P1주차장": "P1 주차장",
        "P2장기주차장": "P2 장기주차장",
        "화물주차장": "화물터미널주차장",
    },
    "GMP": {
        "국제선 지하": "국제선 지하주차장",
        "화물청사": "화물청사주차장",
    },
    "PUS": {
        "P3 여객(화물)": "P3 여객(화물)주차장",
    },
}

#: IIAC 명칭 키워드 → 종류. 순서가 의미다(`T1 P5 예약주차장`은 예약, `T2 P1 장기주차타워`는 장기).
_IIAC_CATEGORY_KEYWORDS: tuple[tuple[str, ParkingLotCategory], ...] = (
    ("예약", "reserved"),
    ("장기", "long"),
    ("화물", "cargo"),
    ("단기", "short"),
)
_IIAC_TERMINAL = re.compile(r"T([12])(?![0-9])")


def _required_text(raw: Mapping[str, Any], key: str, what: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise KrairportParseError(f"parking {what} is missing")
    return " ".join(value.split())


def _kac_airport(raw: Mapping[str, Any]) -> tuple[str, str, str | None]:
    from krairport.airports import AIRPORTS

    name_korean = _required_text(raw, "aprKor", "KAC airport name")
    english = raw.get("aprEng")
    name_english = None
    if isinstance(english, str) and english.strip():
        name_english = " ".join(english.split())
    if english is not None and name_english is None:
        raise KrairportParseError("parking KAC airport english name is malformed")
    matches = [
        code
        for code, meta in AIRPORTS.items()
        if meta.provider is Provider.KAC and meta.name_korean == name_korean
    ]
    if len(matches) != 1:
        raise KrairportUnknownAirportError("parking KAC airport name is not a known KAC airport")
    code = matches[0]
    if name_english is not None and name_english.upper() != AIRPORTS[code].name_english.upper():
        raise KrairportParseError("parking KAC airport korean and english names disagree")
    return code, name_korean, name_english


def _iiac_terminal_and_category(name: str) -> tuple[str, ParkingLotCategory]:
    terminal = _IIAC_TERMINAL.match(name)
    if terminal is None:
        raise KrairportParseError("parking IIAC lot name lacks a T1/T2 terminal prefix")
    for keyword, category in _IIAC_CATEGORY_KEYWORDS:
        if keyword in name:
            return f"T{terminal.group(1)}", category
    raise KrairportParseError("parking IIAC lot name has no known lot category")


def parse_parking_lot(raw: Mapping[str, Any], *, provider: ProviderLike) -> ParkingLotRef:
    """현황 원문 한 행의 주차장 식별만 엄격히 해석한다.

    수치·시각이 깨진 행도 주차장은 알 수 있다.
    """
    if not isinstance(raw, Mapping):
        raise KrairportParseError("parking observation must be an object")
    selected = normalize_provider(provider)
    if selected is Provider.KAC:
        code, name_korean, name_english = _kac_airport(raw)
        name = _required_text(raw, "parkingAirportCodeName", "KAC lot name")
        return ParkingLotRef(
            provider=selected,
            airport_code=code,
            airport_name_korean=name_korean,
            airport_name_english=name_english,
            parking_name=name,
            canonical_parking_name=KAC_PARKING_NAME_ALIASES.get(code, {}).get(name, name),
            terminal=None,
            category=None,
        )
    from krairport.airports import AIRPORTS

    name = _required_text(raw, "floor", "IIAC lot name")
    terminal, category = _iiac_terminal_and_category(name)
    icn = AIRPORTS["ICN"]
    return ParkingLotRef(
        provider=selected,
        airport_code="ICN",
        airport_name_korean=icn.name_korean or "인천국제공항",
        airport_name_english=icn.name_english,
        parking_name=name,
        canonical_parking_name=name,
        terminal=terminal,
        category=category,
    )


def parse_parking_capacity(raw: Mapping[str, Any], *, provider: ProviderLike) -> int:
    """원천이 보고한 총면수만 엄격히 해석한다(정확히 0이면 폐쇄 신호). 해석 불가는 오류다."""
    if not isinstance(raw, Mapping):
        raise KrairportParseError("parking observation must be an object")
    key = "parkingFullSpace" if normalize_provider(provider) is Provider.KAC else "parkingarea"
    return _count(raw.get(key))


def parse_parking_observation(
    raw: Mapping[str, Any], *, provider: ProviderLike
) -> ParkingObservation:
    """현황 원문 한 행을 주차장·총면수·점유면수·KST 관측시각으로 엄격히 해석한다."""
    lot = parse_parking_lot(raw, provider=provider)
    values = parse_parking_snapshot_values(raw, provider=provider)
    return ParkingObservation(
        lot=lot,
        total_spaces=values.total_spaces,
        occupied_spaces=values.occupied_spaces,
        observed_at=values.observed_at,
        raw=dict(raw),
    )


# --- 요금 ---------------------------------------------------------------------------------


def parse_kac_parking_fee(raw: Mapping[str, Any], *, airport_code: str) -> ParkingFee:
    """KAC `AirportParkingFee/parkingfee` 원문 한 행을 `parking_fees()`와 같은 규칙으로 해석한다."""
    from krairport._routing import ensure_kac_airport
    from krairport.providers.kac import _build_parking_fee

    if not isinstance(raw, Mapping):
        raise KrairportParseError("parking fee row must be an object")
    return _build_parking_fee(raw, requested_airport_code=ensure_kac_airport(airport_code))


#: IIAC 요금표 id → (일 최대요금 id, 종류, 적용 주차장). 원천 표는 소형차·평일휴일 공통이다.
IIAC_PARKING_FEE_PROFILES: Mapping[str, tuple[str, ParkingLotCategory, tuple[str, ...]]] = {
    "FB00000001": ("NF00000001", "short", ("T1 단기주차장", "T2 단기주차장")),
    "FB00000002": ("NF00000002", "long", ("T1 장기주차장", "T2 장기주차장")),
    "FB00000003": ("NF00000003", "reserved", ("T1 예약주차장", "T2 예약주차장")),
}
_HHMM = re.compile(r"(?<![0-9])([0-9]{2}):([0-9]{2})(?![0-9])")
_WON = re.compile(r"(?<![0-9,])([0-9][0-9,]*)\s*원")


def _won(description: str) -> int:
    amounts = _WON.findall(description)
    if len(amounts) != 1:
        raise KrairportParseError("parking IIAC fee description must have exactly one won amount")
    text = amounts[0]
    if "," in text and re.fullmatch(r"[1-9][0-9]{0,2}(?:,[0-9]{3})+", text) is None:
        raise KrairportParseError("parking IIAC fee amount has malformed digit grouping")
    value = int(text.replace(",", ""))
    if not 0 < value <= 10_000_000:
        raise KrairportParseError("parking IIAC fee amount must be a positive bounded integer")
    return value


def _minutes(description: str) -> int:
    durations = _HHMM.findall(description)
    if len(durations) != 1:
        raise KrairportParseError("parking IIAC fee description must have exactly one HH:MM")
    hours, minutes = (int(part) for part in durations[0])
    if minutes >= 60 or hours * 60 + minutes <= 0:
        raise KrairportParseError("parking IIAC fee duration must be a positive HH:MM")
    return hours * 60 + minutes


def _iiac_fee_timestamp(value: Any) -> datetime | None:
    """원천 `datetime`을 앞 14(또는 12)자리 숫자로 정규화해 KST로 읽는다.

    실응답은 `YYYYMMDDHHMM`이다. `…000000.000`·17자리·`YYYY-MM-DD HH:MM[:SS]` 표기도 같은 시각으로
    읽는다. 12자리 미만이거나 달력에 없는 값은 None이다(행 값은 쓰되 시각 근거로는 쓰지 않는다).
    """
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    digits = "".join(ch for ch in str(value) if ch.isascii() and ch.isdigit())
    if len(digits) >= 14:
        digits = digits[:14]
    elif len(digits) >= 12:
        digits = digits[:12]
    else:
        return None
    try:
        return parse_kst_datetime(digits, require_time=True)
    except (TypeError, ValueError, OverflowError):
        return None


def _iiac_fee_amount(text: str) -> tuple[int, int] | KrairportParseError:
    try:
        return _minutes(text), _won(text)
    except KrairportParseError as exc:
        return exc


def parse_iiac_parking_fees(items: Sequence[Mapping[str, Any]]) -> list[IiacParkingFee]:
    """IIAC `ParkingChargeInfo/getParkingChargeInformation` 원문 항목 전체를 요금표로 해석한다.

    실응답(2026-12-02, 35행)은 `FB/NF00000001~15` 15개 표를 준다. 이 중 단기·장기·예약
    (`IIAC_PARKING_FEE_PROFILES`)만 해석하고 나머지 id의 행은 `chardesc`를 보기 전에 건너뛴다.

    알려진 표에서 필수 규칙을 찾지 못할 때만 `KrairportParseError`다: 추가 단위(`HH:MM 초과 … N원`),
    일 최대(`최대 … N원`), 있는데 해석되지 않는 기본(`최초 HH:MM … N원`), 표의 유효한 `datetime`.
    기본 설명이 아예 없으면 원천 표기대로 첫 구간도 추가 단위로 과금된다(`basic_* = unit_*`).
    그 밖의 설명(모르는 문구·중복·여분의 최대 행·설명 없는 행)은 건너뛰고 `skipped_descriptions`로
    세며 `krairport` logger WARNING과 `KrairportSchemaDriftWarning`으로 알린다.
    요금표·최대요금 중 한쪽만 있거나 알려진 표가 하나도 없는 응답도 오류다.
    """
    if isinstance(items, (str, bytes)) or not isinstance(items, Sequence):
        raise KrairportParseError("parking IIAC fee items must be a list")
    known_ids = set(IIAC_PARKING_FEE_PROFILES) | {
        max_id for max_id, _, _ in IIAC_PARKING_FEE_PROFILES.values()
    }
    by_id: dict[str, list[Mapping[str, Any]]] = {}
    for item in items:
        if not isinstance(item, Mapping):
            raise KrairportParseError("parking IIAC fee item must be an object")
        charge_id = item.get("charid")
        charge_id = charge_id.strip() if isinstance(charge_id, str) else None
        if charge_id not in known_ids:
            continue  # 다른 요금 안내(경차·화물·정기권 등)다. 설명을 보지 않는다.
        by_id.setdefault(charge_id, []).append(item)
    fees: list[IiacParkingFee] = []
    skipped_total = 0
    for fee_id, (max_id, category, names) in IIAC_PARKING_FEE_PROFILES.items():
        fee_items, max_items = by_id.get(fee_id, []), by_id.get(max_id, [])
        if not fee_items and not max_items:
            continue
        if not fee_items or not max_items:
            raise KrairportParseError("parking IIAC fee table lacks its fee or daily max rows")
        skipped = 0
        basic: tuple[int, int] | KrairportParseError | None = None
        unit: tuple[int, int] | None = None
        unit_error: KrairportParseError | None = None
        for item in fee_items:
            raw_text = item.get("chardesc")
            text = " ".join(raw_text.split()) if isinstance(raw_text, str) else ""
            if text.startswith("최초") and basic is None:
                basic = _iiac_fee_amount(text)
            elif "초과" in text and not text.startswith("최초") and unit is None:
                parsed = _iiac_fee_amount(text)
                if isinstance(parsed, KrairportParseError):
                    unit_error, skipped = parsed, skipped + 1
                else:
                    unit = parsed
            else:
                skipped += 1
        if isinstance(basic, KrairportParseError):
            raise KrairportParseError(f"parking IIAC fee base charge is unparsable: {basic}")
        if unit is None:
            detail = f": {unit_error}" if unit_error is not None else ""
            raise KrairportParseError(f"parking IIAC fee table lacks its per-unit charge{detail}")
        daily_max: int | None = None
        max_error: KrairportParseError | None = None
        for item in max_items:
            raw_text = item.get("chardesc")
            text = " ".join(raw_text.split()) if isinstance(raw_text, str) else ""
            if daily_max is None and "최대" in text:
                try:
                    daily_max = _won(text)
                    continue
                except KrairportParseError as exc:
                    max_error = exc
            skipped += 1
        if daily_max is None:
            detail = f": {max_error}" if max_error is not None else ""
            raise KrairportParseError(f"parking IIAC fee table lacks its daily max{detail}")
        stamps = [_iiac_fee_timestamp(item.get("datetime")) for item in [*fee_items, *max_items]]
        valid = [stamp for stamp in stamps if stamp is not None]
        if not valid:
            raise KrairportParseError("parking IIAC fee table has no valid datetime")
        basic_minutes, basic_fee = basic if basic is not None else unit
        skipped_total += skipped
        fees.append(
            IiacParkingFee(
                charge_id=fee_id,
                daily_max_charge_id=max_id,
                category=category,
                parking_names=names,
                basic_minutes=basic_minutes,
                basic_fee=basic_fee,
                unit_minutes=unit[0],
                unit_fee=unit[1],
                daily_max_fee=daily_max,
                updated_at=max(valid),
                skipped_descriptions=skipped,
                raw_charge_items=tuple(dict(item) for item in fee_items),
                raw_daily_max_items=tuple(dict(item) for item in max_items),
            )
        )
    if not fees:
        raise KrairportParseError("parking IIAC fee response has no known fee table")
    if skipped_total:
        message = (
            "IIAC ParkingChargeInfo: 알려진 요금표에서 해석하지 않은 설명 "
            f"{skipped_total}행을 건너뛰었다"
        )
        _logger.warning(message)
        warnings.warn(message, KrairportSchemaDriftWarning, stacklevel=2)
    return fees


def _source_urls() -> Mapping[str, str]:
    from krairport.providers import iiac, kac

    return {
        "kac_parking": kac.PARKING_REALTIME_URL,
        "kac_parking_fee": f"{kac.PARKING_FEE_BASE}/parkingfee",
        "iiac_parking": f"{iiac.PARKING_BASE}/getTrackingParking",
        "iiac_parking_fee": f"{iiac.PARKING_FEE_BASE}/getParkingChargeInformation",
    }


#: 주차 현황·요금 원천 URL(감사 기록용 라벨). 실제 호출은 client 메서드가 같은 값을 쓴다.
PARKING_SOURCE_URLS: Mapping[str, str] = _source_urls()
