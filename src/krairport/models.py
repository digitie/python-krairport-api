"""공개 응답 모델."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from krairport.enums import AirportType, Direction, Provider
from krairport.geo import Coordinate
from krairport.types import RawRecord


class KrairportModel(BaseModel):
    """공개 불변 응답 모델의 기본 클래스."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    def to_dict(self) -> dict[str, Any]:
        """Pydantic v2 직렬화로 JSON에 바로 쓸 수 있는 dict를 반환합니다."""

        return self.model_dump(mode="json")

    def to_json(self) -> str:
        """Pydantic v2 직렬화로 JSON 문자열을 반환합니다."""

        return self.model_dump_json()


T = TypeVar("T")


class PaginatedResult(KrairportModel, Generic[T]):
    """Uniform page container for provider list/search responses."""

    total: int = 0
    page: int = 1
    size: int = 10
    items: list[T] = Field(default_factory=list)

    def __iter__(self) -> Iterator[T]:  # type: ignore[override]
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)

    def extend(self, items: Sequence[T]) -> None:
        self.items.extend(items)


class ParkingSnapshotValues(KrairportModel):
    """원문 숫자와 KST 관측시각을 엄격히 해석한 값이다. 현재시각 fallback은 없다."""

    total_spaces: int
    occupied_spaces: int
    observed_at: datetime


ParkingLotCategory = Literal["short", "long", "reserved", "cargo"]


class ParkingLotRef(KrairportModel):
    """주차 현황 원문 한 행이 가리키는 주차장. 수치·시각은 보지 않는다.

    `parking_name`은 원천 명칭(공백만 정규화), `canonical_parking_name`은 같은 기관의 요금
    원천과 맞춘 공식 명칭이다(KAC 실시간 `국제선 지하` → 요금 `국제선 지하주차장`).
    IIAC는 두 값이 같다. `terminal`·`category`는 IIAC 명칭에서만 해석하고 KAC는 None이다.
    """

    provider: Provider
    airport_code: str
    airport_name_korean: str
    airport_name_english: str | None
    parking_name: str
    canonical_parking_name: str
    terminal: str | None
    category: ParkingLotCategory | None


class ParkingObservation(KrairportModel):
    """엄격히 해석한 주차 현황 한 행. 누락·오류 값을 0이나 현재시각으로 바꾸지 않는다."""

    lot: ParkingLotRef
    total_spaces: int
    occupied_spaces: int
    observed_at: datetime
    raw: RawRecord = Field(default_factory=dict, repr=False)


class IiacParkingFee(KrairportModel):
    """IIAC `ParkingChargeInfo` 요금 설명(`charid`/`chardesc`)을 해석한 소형차 요금표 하나.

    한 요금표(`charge_id`)가 `parking_names`의 T1/T2 주차장에 함께 적용된다. 원천은 평일·휴일과
    대형차를 구분하지 않는다. 기본 구간 설명이 없으면 원천 표기대로 첫 구간도 추가 단위로
    과금되므로 `basic_*`는 `unit_*`와 같다. 금액은 원, 시간은 분이다. `updated_at`은 표 행들의 원천
    `datetime`(분 단위, 실응답 `YYYYMMDDHHMM`) 중 가장 늦은 KST 시각이다.
    """

    charge_id: str
    daily_max_charge_id: str
    category: ParkingLotCategory
    parking_names: tuple[str, ...]
    basic_minutes: int
    basic_fee: int
    unit_minutes: int
    unit_fee: int
    daily_max_fee: int
    updated_at: datetime
    #: 이 표에서 해석하지 않고 건너뛴 설명 행 수(모르는 문구·중복·여분의 최대 행). 0이 정상이다.
    skipped_descriptions: int = 0
    raw_charge_items: tuple[RawRecord, ...] = Field(default=(), repr=False)
    raw_daily_max_items: tuple[RawRecord, ...] = Field(default=(), repr=False)


class ParkingRawSet(KrairportModel):
    """원천 total과 실제 페이지를 모두 검증한 주차장 원시 집합이다."""

    provider: Provider
    items: tuple[dict[str, Any], ...]
    total_count: int
    page_count: int
    page_size: int
    wire_page_metadata: bool


class Flight(KrairportModel):
    provider: Provider
    airport_code: str
    flight_id: str
    flight_unique_id: str | None
    direction: Direction
    airline_name: str | None
    airline_code: str | None
    departure_airport_code: str | None
    arrival_airport_code: str | None
    scheduled_at: datetime | None
    estimated_at: datetime | None
    status_korean: str | None
    status_english: str | None
    terminal: str | None
    gate: str | None
    codeshare: bool | None
    master_flight_id: str | None = None
    departure_airport_name: str | None = None
    arrival_airport_name: str | None = None
    line_type: str | None = None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class FlightStatusReport(KrairportModel):
    """하루 출도착 전체 조회 결과와 행 단위 이탈 집계(사유 → 행 수). 행 값은 담지 않는다."""

    flights: list[Flight]
    #: 버린 행(편명·예정시각 없음, 해석할 수 없는 예정시각 등).
    dropped_rows: dict[str, int] = Field(default_factory=dict)
    #: 남겼지만 값 일부를 비운 행(해석할 수 없는 변경시각, 알 수 없는 공동운항 구분 등).
    flagged_rows: dict[str, int] = Field(default_factory=dict)
    #: 대표 운항편을 응답 안에서 찾지 못해 `master_flight_id`를 비운 판매편 수.
    orphan_codeshares: int = 0
    #: 조회 중 페이지가 바뀌어 한 방향을 다시 읽은 횟수.
    rereads: int = 0


class AircraftAssignment(KrairportModel):
    airport_code: str
    flight_id: str
    flight_unique_id: str | None
    aircraft_registration: str | None
    aircraft_type: str | None
    airline_name: str | None
    scheduled_at: datetime | None
    estimated_at: datetime | None
    gate: str | None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class ParkingFee(KrairportModel):
    airport_code: str
    parking_name: str | None
    small_basic_minutes: int | None
    small_basic_fee: int | None
    large_basic_minutes: int | None
    large_basic_fee: int | None
    small_daily_max_fee: int | None
    large_daily_max_fee: int | None
    airport_name: str | None = None
    small_free_minutes: int | None = None
    small_unit_minutes: int | None = None
    small_unit_fee: int | None = None
    large_free_minutes: int | None = None
    large_unit_minutes: int | None = None
    large_unit_fee: int | None = None
    small_holiday_free_minutes: int | None = None
    small_holiday_basic_minutes: int | None = None
    small_holiday_basic_fee: int | None = None
    small_holiday_unit_minutes: int | None = None
    small_holiday_unit_fee: int | None = None
    small_holiday_daily_max_fee: int | None = None
    large_holiday_free_minutes: int | None = None
    large_holiday_basic_minutes: int | None = None
    large_holiday_basic_fee: int | None = None
    large_holiday_unit_minutes: int | None = None
    large_holiday_unit_fee: int | None = None
    large_holiday_daily_max_fee: int | None = None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class ParkingAreaStatus(KrairportModel):
    airport_code: str
    terminal: str | None
    parking_area: str
    occupied: int | None
    capacity: int | None
    updated_at: datetime | None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class ArrivalCongestion(KrairportModel):
    terminal: str
    entry_gate: str
    flight_id: str | None
    airport_code: str | None
    gate_number: str | None
    scheduled_at: datetime | None
    estimated_at: datetime | None
    korean_count: int | None
    foreign_count: int | None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class PassengerForecast(KrairportModel):
    display_date: str
    time_range: str
    t1_arrival_east: int | None
    t1_arrival_west: int | None
    t1_departure_total: int | None
    t2_arrival_total: int | None
    t2_departure_total: int | None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class FlightSchedule(KrairportModel):
    provider: Provider
    direction: Direction
    flight_id: str
    airline_code: str | None
    airline_name: str | None
    departure_airport_code: str | None
    arrival_airport_code: str | None
    scheduled_time: str | None
    start_date: str | None
    end_date: str | None
    days: str | None
    season: str | None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class AirportFacility(KrairportModel):
    provider: Provider
    airport_code: str | None
    terminal: str | None
    name: str
    category: str | None
    floor: str | None
    location: str | None
    address: str | None = None
    business_hours: str | None
    telephone: str | None
    coordinate: Coordinate | None = None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class BusRoute(KrairportModel):
    provider: Provider
    airport_code: str | None
    area: str | None
    bus_number: str
    bus_class: str | None
    operator: str | None
    platform: str | None
    adult_fare: int | None
    route_info: str | None
    first_time_to_airport: str | None
    last_time_to_airport: str | None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class TaxiStatus(KrairportModel):
    provider: Provider
    airport_code: str | None
    terminal: str | None
    stand: str | None
    seoul_count: int | None
    incheon_count: int | None
    gyeonggi_count: int | None
    intercity_count: int | None
    deluxe_count: int | None
    jumbo_count: int | None
    updated_at: datetime | None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class WorldWeather(KrairportModel):
    direction: Direction
    flight_id: str | None
    airline_name: str | None
    airport_code: str | None
    airport_name: str | None
    scheduled_at: datetime | None
    estimated_at: datetime | None
    terminal: str | None
    weather: str | None
    temperature: float | None
    feels_like: float | None
    humidity: int | None
    wind_speed: float | None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class ServiceDestination(KrairportModel):
    airport_code: str | None
    airport_name: str | None
    city_code: str | None
    city_name: str | None
    country_name: str | None
    coordinate: Coordinate | None = None
    raw: RawRecord = Field(default_factory=dict, repr=False)


class AirportMetadata(KrairportModel):
    code: str
    provider: Provider
    name_english: str
    name_korean: str | None = None
    icao_code: str | None = None
    municipality: str | None = None
    country_code: str = "KR"
    timezone: str = "Asia/Seoul"
    coordinate: Coordinate | None = None
    elevation_ft: int | None = None
    airport_type: AirportType = AirportType.UNKNOWN
    active: bool = True
    source: str | None = None
