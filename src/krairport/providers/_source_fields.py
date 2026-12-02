"""원천 operation별 "모델 필드 → 원천 키" 표. 형식 변경 감지(`krairport._drift`)에 쓴다.

각 필드의 alias는 같은 패키지 파서(`kac.py`·`iiac.py`의 `_build_*`)가 그 모델 필드에 읽는 키와
정확히 같아야 하고, `known_keys`는 그 파서가 읽는 나머지 키를 모두 담아야 한다. 둘 다
`tests/test_schema_drift.py`가 파서 소스를 `ast`로 읽어 확인한다.
파서 alias를 바꾸면 이 표도 바꾼다.

검증 여부(`verified`·`unverified`)와 미검증 → 검증 승격 절차는 `krairport._drift` 문서를 따른다.
실응답 표본: `tests/data/live_20261202/`, `tests/fixtures/`의 `kac_gmp_codeshare_20261025.json`·
`kac_parking_realtime_observed.json`·`iiac_parking_fractional_timestamp.json`.
"""

from __future__ import annotations

from krairport._drift import SourceFields


def _keys(*names: str) -> frozenset[str]:
    return frozenset(names)


# --- 실응답으로 검증한 표 ---------------------------------------------------------------------

# B551178 flight-status depart/arrival. 2026-10-25 GMP 100행·2026-12-02 GMP/CJU 각 5행에서
# 아래 키가 모든 행에 있었다. 실응답에 없는 airline_code·status_english·terminal·gate는
# 원천이 보내지 않으므로 검사하지 않는다(그 키는 known_keys).
KAC_FLIGHT = SourceFields(
    endpoint="KAC flight-status",
    fields={
        "flight_id": ("flightId", "flightid", "flight_id", "airFln", "schFln"),
        "flight_unique_id": ("f_id", "fid", "schFID"),
        "airline_name": ("airline", "airlineKorean", "airlineEnglish"),
        "departure_airport_code": ("depAirportCode", "dep_airport_code"),
        "arrival_airport_code": ("arrAirportCode", "arrvAirportCode", "arr_airport_code"),
        "departure_airport_name": ("depAirport",),
        "arrival_airport_name": ("arrAirport", "arrvAirport"),
        "line_type": ("line",),
        "scheduled_at": (
            "scheduleDateTime", "scheduledatetime", "scheduleDatetime", "scheduletime",
        ),
        "estimated_at": (
            "estimatedDateTime", "estimateddatetime", "estimatedDatetime", "estimatedtime",
        ),
        "status_korean": ("rmkKor", "remarkKor", "statusKor"),
        "codeshare": ("codeshare", "cdsrYn"),
        "master_flight_id": ("masterflightid",),
    },
    # fid는 실응답 모든 행에 있지만 flight_status는 fid 없는 응답을 편명·예정시각 식별로 받는
    # 대체 경로를 계약으로 둔다(test_kac_codeshare::test_no_fid_*). 그래서 사라지면 경고만 낸다.
    unverified=frozenset({"flight_unique_id"}),
    known_keys=_keys(
        "airlineCode", "airlinecode", "schAirCode", "rmkEng", "remarkEng", "statusEng",
        "terminal", "terminalId", "terminalid", "gate", "gatenumber", "gateNumber",
        # 실응답에 있지만 모델이 읽지 않는 키(_validate_shared_fid가 searchday·io를 본다).
        "searchday", "io", "arrAirportEng", "depAirportEng", "fgenTime",
    ),
)

# B551178 parking-realtime-status. 2026-12-02 GMP 5행·kac_parking_realtime_observed.json.
# 실응답에 airport_code·terminal 키는 없다(요청 공항 코드로 채운다).
KAC_PARKING_STATUS = SourceFields(
    endpoint="KAC parking-realtime-status",
    fields={
        "parking_area": (
            "parkingName", "parkingArea", "parkingAirportName", "parkingAirportCodeName",
        ),
        "occupied": ("parkingOccupiedSpace", "occupied", "parkingIstay"),
        "capacity": ("parkingTotalSpace", "capacity", "parkingFullSpace"),
        "updated_at": ("sysGetdate", "datetm", "updateTime", "parkingGetdate", "parkingGettime"),
    },
    known_keys=_keys(
        "airportCode", "parkingAirportCode", "schAirportCode", "terminal", "terminalId",
        "aprKor", "aprEng", "parkingIincnt", "parkingIoutcnt",
    ),
)

# B551177 StatusOfParking/getTrackingParking. 2026-11-13·2026-12-02 실응답 키는
# floor(이름)·parking(점유)·parkingarea(면수)·datetm 네 개뿐이다.
IIAC_PARKING_STATUS = SourceFields(
    endpoint="IIAC StatusOfParking/getTrackingParking",
    fields={
        "parking_area": ("floor", "parkingArea", "parkingName"),
        "occupied": ("parking", "parkingIstay", "occupied", "parkingCount"),
        "capacity": ("parkingarea", "parkingFullSpace", "capacity", "totalCount"),
        "updated_at": ("datetm", "updatedAt", "sysGetdate"),
    },
    known_keys=_keys("terminal", "terminalid", "terno"),
)

# B551177 StatusOfPassengerFlightsDeOdp 하루 전체
# (`IiacClient.flight_status`, `_build_status_flight`). 2026-12-02 인천 실응답 4페이지
# (출발 1179·도착 1166행)에서 아래 키가 모든 행에 있었다(값이 null인 행 포함).
# 행 고정 표본: `tests/fixtures/iiac_icn_flights_20261202.json`. `airport`(상대 공항 이름)는
# 출발·도착 모두 같은 키라 이름 필드 둘에 겹치므로 known_keys에 둔다.
IIAC_FLIGHT_STATUS = SourceFields(
    endpoint="IIAC StatusOfPassengerFlightsDeOdp",
    fields={
        "flight_id": ("flightId",),
        "flight_unique_id": ("fid",),
        "scheduled_at": ("scheduleDateTime",),
        "estimated_at": ("estimatedDateTime",),
        "airline_name": ("airline",),
        "codeshare": ("codeshare",),
        "master_flight_id": ("masterflightid",),
        "status_korean": ("remark",),
        "terminal": ("terminalid",),
        "gate": ("gatenumber",),
        "line_type": ("typeOfFlight",),
    },
    known_keys=_keys(
        "airport", "airportCode",
        # 파서는 읽지 않지만 실응답에 있는 키(처음 보는 키 오보 방지).
        "chkinrange", "fstandposition", "carousel", "exitnumber",
    ),
)

# --- 미검증 표(경고만) ------------------------------------------------------------------------

# openapi.airport.co.kr AirportParkingFee. 2026-12-02 http·https 모두 접속되지 않아 실응답 미확인.
# 식별 필드(parking_name)만 검증으로 두고 요금 필드는 미검증이다.
_FEE_UNVERIFIED = (
    "small_basic_minutes", "small_basic_fee", "large_basic_minutes", "large_basic_fee",
    "small_daily_max_fee", "large_daily_max_fee",
)
KAC_PARKING_FEE = SourceFields(
    endpoint="KAC AirportParkingFee/parkingfee",
    fields={
        "parking_name": ("parkingParkingName", "parkingName", "parkingArea", "parkingDiv"),
        "small_basic_minutes": ("parkingBasicM",),
        "small_basic_fee": ("parkingBasicAccount",),
        "large_basic_minutes": ("parkingBasicMd",),
        "large_basic_fee": ("parkingBasicAccountd",),
        "small_daily_max_fee": (
            "parkingMaxAccount", "parkingDayMaxAccount", "parkingOneDayAccount",
        ),
        "large_daily_max_fee": (
            "parkingMaxAccountd", "parkingDayMaxAccountd", "parkingOneDayAccountd",
        ),
    },
    unverified=frozenset(_FEE_UNVERIFIED),
    known_keys=_keys(
        "airportCode", "schAirportCode", "siteName", "parkingFreeM", "parkingMinuteM",
        "parkingMinuteAccount", "parkingFreeMd", "parkingMinuteMd", "parkingMinuteAccountd",
        "parkingHoliFreeM", "parkingHoliBasicM", "parkingHoliBasicAccount", "parkingHoliMinuteM",
        "parkingHoliMinuteAccount", "parkingHoliMaxAccount", "parkingHoliFreeMd",
        "parkingHoliBasicMd", "parkingHoliBasicAccountd", "parkingHoliMinuteMd",
        "parkingHoliMinuteAccountd", "parkingHoliMaxAccountd",
    ),
)

# 아래 openapi.airport.co.kr operation도 2026-12-02 접속 불가 — 식별 필드만, 미검증.
KAC_AIRCRAFT = SourceFields(
    endpoint="KAC FlightStatusAPLList/getFlightStatusAPLList",
    fields={
        "flight_id": ("airFln", "flightId", "flight_id", "schFln"),
        "scheduled_at": ("scheduleDateTime", "scheduledatetime", "scheduletime"),
    },
    verified=False,
    known_keys=_keys(
        "airport", "airportCode", "schAirCode", "f_id", "fid", "schFID", "aplRegNo",
        "aircraftRegistration", "schAPLno", "aircraftType", "aircrafttype", "schAPM",
        "airlineKorean", "airlineEnglish", "airline", "estimatedDateTime", "estimateddatetime",
        "estimatedtime", "boardingKor", "boardingEng", "gate", "gatenumber",
    ),
)

KAC_FLIGHT_SCHEDULE = SourceFields(
    endpoint="KAC FlightScheduleList",
    fields={
        "flight_id": ("domesticNum", "internationalNum", "flightNum"),
        "scheduled_time": ("domesticStartTime", "internationalTime"),
    },
    verified=False,
    known_keys=_keys(
        "airlineKorean", "airlineEnglish", "airline", "startcity", "schDeptCityCode",
        "deptCityCode", "arrivalcity", "schArrvCityCode", "arrvCityCode", "domesticStdate",
        "internationalStdate", "domesticEddate", "internationalEddate", "domesticMon",
        "internationalMon", "days",
    ),
)

# geo.Coordinate.from_mapping·address_from_mapping이 읽는 키.
_COORDINATE_KNOWN = _keys(
    "lat", "latitude", "mapY", "map_y", "mapy", "y", "yValue", "lcLatitude", "위도", "lon", "lng",
    "longitude", "mapX", "map_x", "mapx", "x", "xValue", "lcLongitude", "경도", "address", "addr",
    "address1", "address2", "roadAddress", "roadAddr", "jibunAddress", "jibunAddr", "주소",
)

_FACILITY_KNOWN = _keys(
    "apcd", "airportCode", "terminal", "terminalId", "terminalid", "terno", "lclas", "category",
    "facilityType", "floor", "floorInfo", "loc", "location", "area", "operTime",
    "businessHours", "hours", "tel", "telephone", "phone",
)

KAC_FACILITY = SourceFields(
    endpoint="KAC AirportFacilities/getAirportFacilities",
    fields={"name": ("facilityNm", "facilityName", "name")},
    verified=False,
    known_keys=_FACILITY_KNOWN | _COORDINATE_KNOWN,
)

_BUS_KNOWN = _keys(
    "airportCode", "schAirport", "area", "region", "busclass", "busClass", "busType", "company",
    "operator", "busCompany", "buscompany", "t1wdayt", "platform", "rideLocation", "busstop",
    "adultfare", "adultFare", "fare", "routeinfo", "routeInfo", "route", "toawfirst", "firstTime",
    "toawlast", "lastTime",
)

KAC_BUS = SourceFields(
    endpoint="KAC AirportBusInfo/businfo",
    fields={"bus_number": ("busnumber", "busNo", "busNum")},
    verified=False,
    known_keys=_BUS_KNOWN,
)

_TAXI_KNOWN = _keys(
    "terno", "terminal", "terminalId", "stand", "taxistand", "bestVantaxistand",
    "incheontaxicnt", "incheonCount", "gyenggitaxicnt", "gyeonggiCount", "intercitytaxicnt",
    "intercityCount", "besttaxicnt", "deluxeCount", "jumbotaxicnt", "jumboCount", "datetm",
    "updatedAt", "sysGetdate",
)

KAC_JEJU_TAXI = SourceFields(
    endpoint="KAC taxiWaitInfo/getJejuTaxiWaitInfo",
    fields={"seoul_count": ("seoultaxicnt", "seoulCount")},
    verified=False,
    known_keys=_TAXI_KNOWN,
)

# B551177 StatusOfPassengerFlights(De)Odp 한 페이지(`departures`/`arrivals`의 `_build_flight`).
# 이 파서의 alias 묶음은 실응답 키와 다르다(`remark`·`airportCode` 등을 읽지 않는다).
# DeOdp 실응답 키는 위 `IIAC_FLIGHT_STATUS`가 검증했다. 당일 Odp는 실응답 미확인이라
# 이 표는 미검증으로 둔다.
# 상태 문구의 실제 키는 kor-travel-transport 운영 파서로 보아 `remark`인데, 파서는
# remarkKor·rmkKor·statusKor만 읽는다(status_korean은 검사하지 않는다 — 파서 정정은 별도).
IIAC_FLIGHT = SourceFields(
    endpoint="IIAC StatusOfPassengerFlights",
    fields={
        "flight_id": ("flightId", "flight_id", "airFln", "airfln"),
        "scheduled_at": ("scheduleDateTime", "scheduledatetime", "scheduletime"),
    },
    verified=False,
    known_keys=_keys(
        "f_id", "fid", "ufid", "airline", "airlineKorean", "airlineEnglish", "airlineNm",
        "airlineCode", "airport", "departureAirportCode", "depAirportCode", "arrivedKor",
        "arrAirportCode", "destinationAirportCode", "estimatedDateTime", "estimateddatetime",
        "estimatedtime", "remarkKor", "rmkKor", "statusKor", "remarkEng", "rmkEng", "statusEng",
        "terminalid", "terminalId", "terminal", "gatenumber", "gateNumber", "gate", "codeshare",
        "cdsrYn",
        # transport 운영 파서가 읽는 실제 키(모델은 읽지 않음).
        "remark", "typeOfFlight", "airportCode", "chkinrange", "masterflightid",
    ),
)

IIAC_ARRIVAL_CONGESTION = SourceFields(
    endpoint="IIAC StatusOfArrivals/getArrivalsCongestion",
    fields={"entry_gate": ("entrygate", "entryGate", "gatearea", "gate")},
    verified=False,
    known_keys=_keys(
        "terno", "terminal", "terminalid", "flightid", "flight_id", "flightId", "airport",
        "airportcode", "airportCode", "gatenumber", "gateNumber", "scheduleDateTime",
        "scheduledatetime", "scheduletime", "estimatedDateTime", "estimateddatetime",
        "estimatedtime", "kor", "korean", "koreanCount", "foreigner", "foreign", "foreignCount",
    ),
)

IIAC_PASSENGER_FORECAST = SourceFields(
    endpoint="IIAC PassengerNoticeKR/getfPassengerNoticeIKR",
    fields={
        "display_date": ("adate", "displayDate"),
        "time_range": ("atime", "timeRange"),
    },
    verified=False,
    known_keys=_keys("t1eg1", "t1eg2", "t1dgsum1", "t2egsum1", "t2dgsum1"),
)

IIAC_TAXI = SourceFields(
    endpoint="IIAC StatusOfTaxi/getTaxiStatus",
    fields={"seoul_count": ("seoultaxicnt", "seoulCount")},
    verified=False,
    known_keys=_TAXI_KNOWN,
)

IIAC_BUS = SourceFields(
    endpoint="IIAC BusInformation/getBusInfo",
    fields={"bus_number": ("busnumber", "busNo", "busNum")},
    verified=False,
    known_keys=_BUS_KNOWN,
)

IIAC_WORLD_WEATHER = SourceFields(
    endpoint="IIAC StatusOfPassengerWorldWeatherInfo",
    fields={"flight_id": ("flightId", "flight_id", "airFln")},
    verified=False,
    known_keys=_keys(
        "airline", "airlineKorean", "airport", "airportCode", "airportNm", "airportName",
        "airportKorean", "scheduleDateTime", "scheduledatetime", "scheduletime",
        "estimatedDateTime", "estimateddatetime", "estimatedtime", "terminalid", "terminal",
        "weather", "wthr", "weatherStatus", "temperature", "temp", "obsrValue", "sensorytem",
        "feelsLike", "humidity", "hum", "wind", "windSpeed",
    ),
)

IIAC_FLIGHT_SCHEDULE = SourceFields(
    endpoint="IIAC PaxFltSched",
    fields={"flight_id": ("flightId", "flight_id", "fltNo")},
    verified=False,
    known_keys=_keys(
        "airlineCode", "airline", "airlineNm", "airlineName", "airlineKorean",
        "departureAirportCode", "depAirportCode", "airport", "arrivalAirportCode",
        "arrAirportCode", "scheduleTime", "scheduletime", "std", "startDate", "stdate",
        "effectiveStartDate", "endDate", "eddate", "effectiveEndDate", "week", "days",
        "dayOfWeek", "season", "seasonCode",
    ),
)


IIAC_SERVICE_DESTINATION = SourceFields(
    endpoint="IIAC StatusOfSrvDestinations/getServiceDestinationInfo",
    fields={"airport_code": ("airportCode", "airport_code", "iata")},
    verified=False,
    known_keys=_keys(
        "airport", "airportName", "airportNm", "cityCode", "city_code", "city", "cityName",
        "cityNm", "country", "countryName", "countryNm",
    ) | _COORDINATE_KNOWN,
)

IIAC_FACILITY = SourceFields(
    endpoint="IIAC StatusOfFacility/getFacilityKR",
    fields={"name": ("facility_nm", "facilityName", "name", "shopName")},
    verified=False,
    known_keys=_FACILITY_KNOWN | _COORDINATE_KNOWN,
)

# B551177 ParkingChargeInfo/getParkingChargeInformation.
# 2026-12-02 실응답 35행의 키는 charid·chardesc·datetime 셋뿐이다
# (tests/data/live_20261202/iiac_parking_charge_info.json).
# 파서는 `krairport.parking.parse_iiac_parking_fees`.
IIAC_PARKING_FEE = SourceFields(
    endpoint="IIAC ParkingChargeInfo/getParkingChargeInformation",
    fields={
        "charge_id": ("charid",),
        "description": ("chardesc",),
        "updated_at": ("datetime",),
    },
)
