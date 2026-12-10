"""GW 출도착의 정상·잘린·중복 페이지를 외부 요청 없이 검증한다."""

from copy import deepcopy
from typing import Any

import pytest

from krairport import KrairportClient
from krairport.exceptions import (
    KrairportAuthError,
    KrairportParseError,
    KrairportRateLimitError,
    KrairportServerError,
)
from tests.conftest import FakeResponse, FakeSession


def _page(
    page: Any = "1", size: Any = "1", total: Any = "1", flight: str = "KE001",
    scheduled: str = "202609290930",
) -> dict[str, Any]:
    return {
        "response": {
            "header": {"resultCode": "00"},
            "body": {
                "pageNo": page,
                "numOfRows": size,
                "totalCount": total,
                "items": {
                    "item": {
                        "flightid": flight,
                        "airline": "대한항공",
                        "rmkKor": "출발",
                        "codeshare": "N",
                        "fid": "000123" + flight,
                        "scheduledatetime": scheduled,
                        "estimateddatetime": "202609290945",
                        "depAirportCode": "GMP",
                        "arrvAirportCode": "CJU",
                        "depAirport": "김포",
                        "arrAirport": "제주",
                        "line": "국내",
                        "masterflightid": "KE001",
                    }
                },
            },
        }
    }


class GatewaySession(FakeSession):
    """공통 HTTP XML 파서를 통과시키는 중첩 XML fixture."""

    def __init__(self, pages: list[dict[str, Any]]) -> None:
        from xml.etree import ElementTree as ET

        def append(parent: ET.Element, data: dict[str, Any]) -> None:
            for key, value in data.items():
                element = ET.SubElement(parent, key)
                if isinstance(value, list):
                    parent.remove(element)
                    for entry in value:
                        append(parent, {key: entry})
                elif isinstance(value, dict):
                    append(element, value)
                elif value is not None:
                    element.text = str(value)

        responses = []
        for page in pages:
            root = ET.Element("response")
            append(root, page["response"])
            responses.append(FakeResponse(text=ET.tostring(root, encoding="unicode")))
        super().__init__(responses)


def _rows(total: int, size: int, *flights: tuple[str, str]) -> dict[str, Any]:
    """`flights`는 (편명, 예정시각 HHMM). 조회일은 2026-09-29, 다음날은 `+HHMM`."""
    page = _page(total=str(total), size=str(size))
    template = page["response"]["body"]["items"]["item"]
    items = []
    for flight, hhmm in flights:
        item = dict(template)
        day = "20260930" if hhmm.startswith("+") else "20260929"
        item.update(flightid=flight, fid="000123" + flight,
                    scheduledatetime=day + hhmm.lstrip("+"))
        items.append(item)
    page["response"]["body"]["items"] = {"item": items} if items else None
    return page


def _empty() -> dict[str, Any]:
    return _rows(0, 2)


def _windows(session: FakeSession) -> list[tuple[str | None, str | None]]:
    return [(c.params.get("from_time"), c.params.get("to_time")) for c in session.calls]


async def test_gateway_reads_clamped_pages_and_both_directions() -> None:
    arrival = _page(flight="KE002")
    row = arrival["response"]["body"]["items"]["item"]
    row["arrAirportCode"] = row.pop("arrvAirportCode")
    session = GatewaySession([
        # 하루 총건수가 한 페이지를 넘는다 → 2페이지 대신 예정시각 구간으로 읽는다.
        _rows(3, 2, ("KE001", "0930"), ("KE009", "1000")),
        _rows(3, 2, ("KE001", "0930"), ("KE009", "1000")),  # 0000~2359: 10:00 이전만 받는다.
        _rows(2, 2, ("KE009", "1000"), ("KE003", "1300")),  # 1000~2359: 다 들어온다.
        arrival,
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(
            airport_code="GMP", searchday="20260929", max_pages=4
        )
    assert [f.flight_id for f in flights] == ["KE001", "KE009", "KE003", "KE002"]
    assert [str(f.direction) for f in flights] == ["departure"] * 3 + ["arrival"]
    assert flights[0].flight_unique_id == "000123KE001"
    assert flights[0].scheduled_at.isoformat() == "2026-09-29T09:30:00+09:00"
    assert flights[0].departure_airport_name == "김포"
    assert flights[0].arrival_airport_name == "제주"
    assert flights[0].arrival_airport_code == flights[3].arrival_airport_code == "CJU"
    assert flights[0].line_type == "국내"
    assert flights[0].raw["masterflightid"] == "KE001"
    assert flights[0].master_flight_id == "KE001"
    assert all(c.params["pageNo"] == 1 for c in session.calls)
    assert all(c.params["numOfRows"] == 100 for c in session.calls)
    assert _windows(session) == [(None, None), ("0000", "2359"), ("1000", "2359"), (None, None)]
    assert [c.url.rsplit("/", 1)[1] for c in session.calls] == [
        "depart", "depart", "depart", "arrival",
    ]


async def test_gateway_cursor_needs_about_one_call_per_page_of_rows() -> None:
    """붐비는 날(방향당 약 300편)도 구간 수가 행 수/페이지 크기 수준이라 예산 20회 안이다."""
    def day(count: int) -> list[tuple[str, str]]:
        return [(f"KE{n:04d}", f"{6 + n * 16 // count:02d}{(n * 7) % 60:02d}")
                for n in range(count)]

    rows = sorted(day(300), key=lambda item: item[1])

    def window(start: str) -> dict[str, Any]:
        chosen = [row for row in rows if row[1] >= start][:100]
        return _rows(sum(1 for row in rows if row[1] >= start), 100, *chosen)

    responses: list[dict[str, Any]] = []
    for _direction in range(2):
        responses.append(_rows(300, 100, *rows[:100]))
        start = "0000"
        while True:
            page = window(start)
            responses.append(page)
            items = page["response"]["body"]["items"]["item"]
            if int(page["response"]["body"]["totalCount"]) <= 100:
                break
            start = max(item["scheduledatetime"][8:] for item in items)
    session = GatewaySession(responses)
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert len(flights) == 600
    assert len(session.calls) <= 12


async def test_gateway_unstable_page_order_is_not_read_by_pages() -> None:
    """2026-12-10 김포: 같은 예정시각 행이 페이지 경계에서 반복·누락됐다. 페이지 2를 읽지 않는다."""
    session = GatewaySession([
        _rows(3, 2, ("KE001", "0930"), ("KE002", "1300")),
        _rows(3, 2, ("KE001", "0930"), ("KE002", "1300")),
        _rows(2, 2, ("KE003", "1300"), ("KE002", "1300")),
        _empty(),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert [f.flight_id for f in flights] == ["KE001", "KE003", "KE002"]
    assert all(c.params["pageNo"] == 1 for c in session.calls)


async def test_gateway_one_minute_over_one_page_fails() -> None:
    session = GatewaySession([
        _rows(3, 2, ("KE001", "0930"), ("KE002", "0930")),
        _rows(3, 2, ("KE001", "0930"), ("KE002", "0930")),  # 0000~: 09:30 이전 행이 없다.
        _rows(3, 2, ("KE001", "0930"), ("KE002", "0930")),  # 0930~: 같은 분이 한 페이지를 넘는다.
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError, match="1분"):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert _windows(session)[1:] == [("0000", "2359"), ("0930", "2359")]


async def test_gateway_lost_row_fails_instead_of_returning_a_short_day() -> None:
    session = GatewaySession([
        _rows(4, 2, ("KE001", "0930"), ("KE002", "1000")),
        # 정렬 가정이 깨져 09:00 편이 첫 응답에 없고 다음 구간(1000~)에도 오지 않는다.
        _rows(4, 2, ("KE001", "0930"), ("KE002", "1000")),
        _rows(2, 2, ("KE002", "1000"), ("KE003", "1300")),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError, match="이어지지"):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")


async def test_gateway_next_day_midnight_row_is_accepted_in_a_window() -> None:
    session = GatewaySession([
        _rows(3, 2, ("KE001", "0930"), ("KE002", "2330")),
        _rows(3, 2, ("KE001", "0930"), ("KE002", "2330")),
        _rows(2, 2, ("KE002", "2330"), ("KE003", "+0010")),
        _empty(),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert flights[-1].scheduled_at.isoformat() == "2026-09-30T00:10:00+09:00"


async def test_gateway_missing_row_hidden_by_growing_total_fails() -> None:
    """정렬이 깨진 응답에서 09:45 편이 빠지고 조회 중 편이 늘어도 마지막 합계로 가려지지 않는다."""
    session = GatewaySession([
        _rows(3, 2, ("KE001", "0930"), ("KE002", "1000")),
        _rows(4, 2, ("KE001", "0930"), ("KE002", "1000")),
        _rows(2, 2, ("KE002", "1000"), ("KE004", "1300")),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError, match="이어지지"):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")


async def test_gateway_next_day_row_in_overflowing_page_is_read_later() -> None:
    session = GatewaySession([
        _rows(3, 2, ("KE001", "2300"), ("KE002", "+0010")),
        _rows(3, 2, ("KE001", "2300"), ("KE002", "+0010")),  # 넘침: 23:00 이전 행만 받는다.
        _rows(3, 3, ("KE001", "2300"), ("KE003", "2330"), ("KE002", "+0010")),
        _empty(),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert [f.flight_id for f in flights] == ["KE001", "KE003", "KE002"]
    assert _windows(session)[1:3] == [("0000", "2359"), ("2300", "2359")]


@pytest.mark.parametrize("hhmm", ["+0100", "+2330"])
async def test_gateway_late_next_day_row_is_rejected(hhmm: str) -> None:
    session = GatewaySession([
        _rows(3, 2, ("KE001", "0930"), ("KE002", "2330")),
        _rows(3, 2, ("KE001", "0930"), ("KE002", "2330")),
        _rows(2, 2, ("KE002", "2330"), ("KE003", hhmm)),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError, match="조회일"):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")


@pytest.mark.parametrize("method", ["departures", "arrivals", "flight_status"])
@pytest.mark.parametrize(
    "code,error", [("22", KrairportRateLimitError), ("30", KrairportAuthError),
                   ("01", KrairportServerError), ("05", KrairportServerError),
                   ("23", KrairportRateLimitError)]
)
async def test_gateway_error_envelope_is_never_an_empty_success(method, code, error):
    session = FakeSession([FakeResponse(text=(
        "<OpenAPI_ServiceResponse><cmmMsgHeader>"
        f"<returnReasonCode>{code}</returnReasonCode>"
        "<returnAuthMsg>fixture-error</returnAuthMsg>"
        "</cmmMsgHeader></OpenAPI_ServiceResponse>"
    ))])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(error):
            await getattr(client.kac, method)(airport_code="GMP", searchday="20260929")
    assert len(session.calls) == 1


async def test_gateway_rejects_repeated_fid_even_when_schedule_changes():
    session = GatewaySession([
        _rows(3, 2, ("KE001", "0930"), ("KE002", "1000")),
        _rows(3, 2, ("KE001", "0930"), ("KE002", "1000")),
        _rows(2, 2, ("KE002", "1000"), ("KE001", "1300")),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError, match="중복"):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert len(session.calls) == 3


@pytest.mark.parametrize("method", ["departures", "arrivals", "flight_status"])
@pytest.mark.parametrize("value", ["20260929", "private-fixture-value"])
async def test_gateway_rejects_missing_time_without_leaking_raw_values(method, value):
    import traceback
    page = _page()
    page["response"]["body"]["items"]["item"]["scheduledatetime"] = value
    session = GatewaySession([page, _page(flight="KE002")])
    query_day = "20260929"
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError) as caught:
            await getattr(client.kac, method)(airport_code="GMP", searchday=query_day)
    assert value not in str(caught.value)
    assert value not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("method", ["departures", "arrivals"])
async def test_gateway_list_rejects_missing_success_header(method):
    page = _page()
    page["response"].pop("header")
    session = GatewaySession([page])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError):
            await getattr(client.kac, method)(airport_code="GMP")


@pytest.mark.parametrize("method", ["departures", "arrivals"])
@pytest.mark.parametrize("fault", ["string", "missing_item", "count_mismatch", "missing_metadata"])
async def test_gateway_list_rejects_malformed_success_body(method, fault):
    page = _page()
    body = page["response"]["body"]
    if fault == "string":
        body["items"] = "upstream-error"
    elif fault == "missing_item":
        body["items"] = {"unexpected": "payload"}
    elif fault == "count_mismatch":
        body["totalCount"] = "0"
    else:
        body.pop("pageNo")
    session = GatewaySession([page])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError):
            await getattr(client.kac, method)(airport_code="GMP")


@pytest.mark.parametrize("field", ["pageNo", "numOfRows", "totalCount"])
@pytest.mark.parametrize("value", [None, "-1", "1.5", "garbage", True])
async def test_gateway_rejects_invalid_page_metadata(field: str, value: Any) -> None:
    page = _page()
    page["response"]["body"][field] = value
    session = GatewaySession([page])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert len(session.calls) == 1


@pytest.mark.parametrize(
    "fault",
    [
        "empty",
        "sum_mismatch",
        "outside_window",
        "other_day",
        "wrong_page",
        "missing_header",
        "missing_body",
        "no_id",
        "no_time",
    ],
)
async def test_gateway_never_returns_partial_success(fault: str) -> None:
    second = _rows(2, 2, ("KE002", "1000"), ("KE003", "1300"))
    body = second["response"]["body"]
    item = body["items"]["item"][1]
    if fault == "empty":
        body["items"] = None
    elif fault == "sum_mismatch":
        body["totalCount"] = "1"
        body["items"]["item"] = body["items"]["item"][:1]
    elif fault == "outside_window":
        item["scheduledatetime"] = "202609290900"
    elif fault == "other_day":
        item["scheduledatetime"] = "202609281300"
    elif fault == "wrong_page":
        body["pageNo"] = "2"
    elif fault == "missing_header":
        second["response"].pop("header")
    elif fault == "missing_body":
        second["response"].pop("body")
    elif fault == "no_id":
        item.pop("flightid")
    elif fault == "no_time":
        item.pop("scheduledatetime")
    first = _rows(3, 2, ("KE001", "0930"), ("KE002", "1000"))
    session = GatewaySession([deepcopy(first), first, second, _empty()])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert len(session.calls) == 3


async def test_gateway_budget_is_shared_between_directions() -> None:
    first = _rows(3, 2, ("KE001", "0930"), ("KE002", "1000"))
    session = GatewaySession([first, deepcopy(first)])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError, match="예산"):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929", max_pages=2)
    assert len(session.calls) == 2


async def test_gateway_empty_success_needs_both_directions() -> None:
    empty = _page(total="0")
    empty["response"]["body"]["items"] = None
    session = GatewaySession([empty, empty])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        assert await client.kac.flight_status(airport_code="GMP", searchday="20260929") == []
    assert len(session.calls) == 2


async def test_gateway_403_never_retries_or_becomes_empty() -> None:
    session = FakeSession([FakeResponse(status_code=403)])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=3) as client:
        with pytest.raises(KrairportAuthError):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert len(session.calls) == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_pages": 0},
        {"max_pages": 101},
        {"num_of_rows": 0},
        {"num_of_rows": True},
        {"searchday": "20260230"},
        {"searchday": "2026-09-29"},
    ],
)
async def test_gateway_invalid_request_never_calls_provider(kwargs: dict[str, Any]) -> None:
    session = FakeSession([])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(ValueError):
            await client.kac.flight_status(
                **{"airport_code": "GMP", "searchday": "20260929", **kwargs}
            )
    assert session.calls == []
