"""원천 operation별 "모델 필드 → 원천 키" 표. 형식 변경 감지(`krairport._drift`)에 쓴다.

각 alias는 같은 패키지 파서(`kac.py`·`iiac.py`)의 `first_value(...)` 인자와 같아야 한다
(`tests/test_schema_drift.py`가 확인한다). 파서 본문은 건드리지 않고 표만 둔다.

판단 기준: 실제 응답 표본(`tests/fixtures/*_observed*`, `tests/data/live_20261202/`)에서 매 행에
키가 있던 필드만 검사한다. 실제 응답에서 확인하지 못한 operation은 식별 필드만 검사한다.
"""

from __future__ import annotations

from krairport._drift import SourceFields

# B551178 flight-status depart/arrival. 2026-10-25 GMP 100행·2026-12-02 GMP/CJU 표본 기준.
KAC_FLIGHT = SourceFields(
    endpoint="KAC flight-status",
    fields={
        "flight_id": ("flightId", "flightid", "flight_id", "airFln", "schFln"),
        "airline_name": ("airline", "airlineKorean", "airlineEnglish"),
        "departure_airport_code": ("depAirportCode", "dep_airport_code"),
        "arrival_airport_code": ("arrAirportCode", "arrvAirportCode", "arr_airport_code"),
        "scheduled_at": (
            "scheduleDateTime", "scheduledatetime", "scheduleDatetime", "scheduletime",
        ),
        "estimated_at": (
            "estimatedDateTime", "estimateddatetime", "estimatedDatetime", "estimatedtime",
        ),
        "status_korean": ("rmkKor", "remarkKor", "statusKor"),
        "codeshare": ("codeshare", "cdsrYn"),
    },
    # 실제 응답에 없는 필드(airline_code·status_english·terminal·gate)는 원천이 보내지 않으므로
    # 검사하지 않는다. fid·line·masterflightid·depAirport도 실제 응답에 있지만 기존 오프라인
    # 시험 표본(kac_departures.xml 등)이 그 키 없는 옛 형태라 이번에는 검사 밖에 둔다
    # (후속 확장 후보).
    known_keys=frozenset({
        "f_id", "fid", "schFID", "airlineCode", "airlinecode", "schAirCode", "depAirport",
        "arrAirport", "arrvAirport", "line", "rmkEng", "remarkEng", "statusEng", "terminal",
        "terminalId", "terminalid", "gate", "gatenumber", "gateNumber", "masterflightid",
        "searchday", "io", "arrAirportEng", "depAirportEng", "fgenTime",
    }),
)

# B551178 parking-realtime-status.
# 2026-12-02 표본·tests/fixtures/kac_parking_realtime_observed.json 기준.
KAC_PARKING_STATUS = SourceFields(
    endpoint="KAC parking-realtime-status",
    fields={
        "parking_area": (
            "parkingName", "parkingArea", "parkingAirportName", "parkingAirportCodeName",
        ),
        "occupied": ("parkingOccupiedSpace", "occupied", "parkingIstay"),
        "capacity": ("parkingTotalSpace", "capacity", "parkingFullSpace"),
        "updated_at": ("sysGetdate", "datetm", "updateTime", "parkingGetdate"),
    },
    # airport_code·terminal은 실제 응답에 키가 없다(요청 공항 코드로 채운다).
    known_keys=frozenset({
        "airportCode", "parkingAirportCode", "schAirportCode", "terminal", "terminalId",
        "parkingGettime", "aprKor", "aprEng", "parkingIincnt", "parkingIoutcnt",
    }),
)

# openapi.airport.co.kr AirportParkingFee. 2026-12-02 접속 불가로 실응답 미확인 — 기본 요금만 검사.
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
)

# 아래 openapi.airport.co.kr operation은 실응답 미확인 — 식별 필드만 검사한다.
KAC_AIRCRAFT = SourceFields(
    endpoint="KAC FlightStatusAPLList/getFlightStatusAPLList",
    fields={
        "flight_id": ("airFln", "flightId", "flight_id", "schFln"),
        "scheduled_at": ("scheduleDateTime", "scheduledatetime", "scheduletime"),
    },
)

KAC_FLIGHT_SCHEDULE = SourceFields(
    endpoint="KAC FlightScheduleList",
    fields={
        "flight_id": ("domesticNum", "internationalNum", "flightNum"),
        "scheduled_time": ("domesticStartTime", "internationalTime"),
    },
)

KAC_FACILITY = SourceFields(
    endpoint="KAC AirportFacilities/getAirportFacilities",
    fields={"name": ("facilityNm", "facilityName", "name")},
)

KAC_BUS = SourceFields(
    endpoint="KAC AirportBusInfo/businfo",
    fields={"bus_number": ("busnumber", "busNo", "busNum")},
)

KAC_JEJU_TAXI = SourceFields(
    endpoint="KAC taxiWaitInfo/getJejuTaxiWaitInfo",
    fields={"seoul_count": ("seoultaxicnt", "seoulCount")},
)

# B551177 StatusOfPassengerFlights(De)Odp. IIAC 실응답 표본은 저장소에 없다(키 미승인).
# 실제 응답 키는 kor-travel-transport 운영 파서(flightId·scheduleDateTime·remark…)로 확인했다.
IIAC_FLIGHT = SourceFields(
    endpoint="IIAC StatusOfPassengerFlights",
    fields={
        "flight_id": ("flightId", "flight_id", "airFln", "airfln"),
        "scheduled_at": ("scheduleDateTime", "scheduledatetime", "scheduletime"),
    },
    # status_korean은 실제 키가 `remark`로 보이는데 파서는 remarkKor·rmkKor·statusKor만 읽는다
    # (이미 어긋난 필드 — 파서 정정은 별도 작업). airline·estimated 등은 실응답 표본이 없어 뺐다.
    known_keys=frozenset({
        "airline", "airlineKorean", "airlineEnglish", "airlineNm", "remarkKor", "statusKor",
        "estimatedDateTime", "estimateddatetime", "estimatedtime", "remark", "typeOfFlight",
        "f_id", "fid", "ufid", "airlineCode", "airport", "departureAirportCode",
        "depAirportCode", "arrivedKor", "arrAirportCode", "destinationAirportCode",
        "remarkEng", "rmkEng", "statusEng", "terminalid", "terminalId", "terminal",
        "gatenumber", "gateNumber", "gate", "codeshare", "cdsrYn",
    }),
)

# B551177 StatusOfParking/getTrackingParking. 2026-11-13·2026-12-02 실응답 키: floor·datetm·
# parkingarea·parking.
IIAC_PARKING_STATUS = SourceFields(
    endpoint="IIAC StatusOfParking/getTrackingParking",
    fields={
        "parking_area": ("parking", "parkingArea", "floor", "parkingName"),
        "occupied": ("parkingIstay", "occupied", "parkingCount"),
        "capacity": ("parkingFullSpace", "capacity", "totalCount"),
        "updated_at": ("datetm", "updatedAt", "sysGetdate"),
    },
    known_keys=frozenset({"terminal", "terminalid", "terno"}),
)

IIAC_ARRIVAL_CONGESTION = SourceFields(
    endpoint="IIAC StatusOfArrivals/getArrivalsCongestion",
    fields={
        "entry_gate": ("entrygate", "entryGate", "gatearea", "gate"),
    },
)

IIAC_PASSENGER_FORECAST = SourceFields(
    endpoint="IIAC PassengerNoticeKR/getfPassengerNoticeIKR",
    fields={
        "display_date": ("adate", "displayDate"),
        "time_range": ("atime", "timeRange"),
    },
)

IIAC_TAXI = SourceFields(
    endpoint="IIAC StatusOfTaxi/getTaxiStatus",
    fields={"seoul_count": ("seoultaxicnt", "seoulCount")},
)

IIAC_BUS = SourceFields(
    endpoint="IIAC BusInformation/getBusInfo",
    fields={"bus_number": ("busnumber", "busNo", "busNum")},
)

IIAC_WORLD_WEATHER = SourceFields(
    endpoint="IIAC StatusOfPassengerWorldWeatherInfo",
    fields={
        "flight_id": ("flightId", "flight_id", "airFln"),
    },
)

IIAC_FLIGHT_SCHEDULE = SourceFields(
    endpoint="IIAC PaxFltSched",
    fields={"flight_id": ("flightId", "flight_id", "fltNo")},
)

IIAC_SERVICE_DESTINATION = SourceFields(
    endpoint="IIAC StatusOfSrvDestinations/getServiceDestinationInfo",
    fields={"airport_code": ("airportCode", "airport_code", "iata")},
)

IIAC_FACILITY = SourceFields(
    endpoint="IIAC StatusOfFacility/getFacilityKR",
    fields={"name": ("facility_nm", "facilityName", "name", "shopName")},
)
