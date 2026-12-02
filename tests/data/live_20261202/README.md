# 2026-12-02 실응답 표본

형식 변경 감지(`tests/test_schema_drift.py`)용으로 읽기 전용 GET 한 번씩 받은 응답의 item 행 앞 5개다.
서비스키·요청 URL은 담지 않았다. 값은 공개 운항·주차 현황이다.

- `kac_flight_status_depart_gmp.json` — B551178 `flight-status/depart`, GMP
- `kac_flight_status_arrival_cju.json` — B551178 `flight-status/arrival`, CJU
- `kac_parking_realtime_gmp.json` — B551178 `parking-realtime-status/info`, GMP
- `iiac_tracking_parking.json` — B551177 `StatusOfParking/getTrackingParking`
- `iiac_parking_charge_info.json` — B551177 `ParkingChargeInfo/getParkingChargeInformation`, 전체 35행
  (totalCount 35, resultCode 00). 2026-12-02 IIAC_SERVICE_KEY로 GET 1회, 이 표본만 전체 행이다.

같은 날 `openapi.airport.co.kr`(주차요금·항공기·스케줄·시설·버스·제주 택시)는 접속되지 않았고,
B551177의 나머지 operation은 로컬 키가 승인되지 않아(`SERVICE_KEY_IS_NOT_REGISTERED_ERROR`) 받지 못했다.
`PassengerNoticeKR/getfPassengerNoticeIKR`는 `NO_OPENAPI_SERVICE_ERROR`(서비스가 없거나 폐기됨)였다.
