"""GW 출도착의 정상·잘린·중복 페이지를 외부 요청 없이 검증한다."""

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
                if isinstance(value, dict):
                    append(element, value)
                elif value is not None:
                    element.text = str(value)

        responses = []
        for page in pages:
            root = ET.Element("response")
            append(root, page["response"])
            responses.append(FakeResponse(text=ET.tostring(root, encoding="unicode")))
        super().__init__(responses)


async def test_gateway_reads_clamped_pages_and_both_directions() -> None:
    arrival = _page(flight="KE002")
    row = arrival["response"]["body"]["items"]["item"]
    row["arrAirportCode"] = row.pop("arrvAirportCode")
    session = GatewaySession([
        _page(total="2"),  # 하루 총건수가 한 페이지를 넘는다 → 페이지 대신 시간 구간으로 읽는다.
        _page(total="1"),
        _page(total="1", flight="KE003", scheduled="202609291300"),
        arrival,
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(
            airport_code="GMP", searchday="20260929", max_pages=4
        )
    assert [f.flight_id for f in flights] == ["KE001", "KE003", "KE002"]
    assert [str(f.direction) for f in flights] == ["departure", "departure", "arrival"]
    assert flights[0].flight_unique_id == "000123KE001"
    assert flights[0].scheduled_at.isoformat() == "2026-09-29T09:30:00+09:00"
    assert flights[0].departure_airport_name == "김포"
    assert flights[0].arrival_airport_name == "제주"
    assert flights[0].arrival_airport_code == flights[2].arrival_airport_code == "CJU"
    assert flights[0].line_type == "국내"
    assert flights[0].raw["masterflightid"] == "KE001"
    assert flights[0].master_flight_id == "KE001"
    assert all(c.params["pageNo"] == 1 for c in session.calls)
    assert all(c.params["numOfRows"] == 100 for c in session.calls)
    assert [(c.params.get("from_time"), c.params.get("to_time")) for c in session.calls] == [
        (None, None), ("0000", "1159"), ("1200", "2359"), (None, None),
    ]
    assert [c.url.rsplit("/", 1)[1] for c in session.calls] == [
        "depart", "depart", "depart", "arrival",
    ]


def _empty() -> dict[str, Any]:
    page = _page(total="0")
    page["response"]["body"]["items"] = None
    return page


async def test_gateway_splits_crowded_window_until_each_fits_one_page() -> None:
    session = GatewaySession([
        _page(total="3"),
        _page(total="2"),  # 0000-1159도 넘친다 → 0000-0559, 0600-1159로 나눈다.
        _page(total="1", flight="KE010", scheduled="202609290500"),
        _page(total="1", flight="KE011", scheduled="202609290930"),
        _page(total="1", flight="KE012", scheduled="202609291300"),
        _empty(),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert [f.flight_id for f in flights] == ["KE010", "KE011", "KE012"]
    assert [(c.params.get("from_time"), c.params.get("to_time")) for c in session.calls] == [
        (None, None), ("0000", "1159"), ("0000", "0559"), ("0600", "1159"),
        ("1200", "2359"), (None, None),
    ]


async def test_gateway_unstable_page_order_is_not_read_by_pages() -> None:
    """2026-12-10 김포: 같은 예정시각 행이 페이지 경계에서 반복·누락됐다. 페이지 2를 읽지 않는다."""
    session = GatewaySession([
        _page(total="2"),
        _page(total="1"),
        _page(total="1", flight="KE002", scheduled="202609291300"),
        _empty(),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert [f.flight_id for f in flights] == ["KE001", "KE002"]
    assert all(c.params["pageNo"] == 1 for c in session.calls)


async def test_gateway_one_minute_window_over_one_page_fails() -> None:
    pages = [_page(total="2")] + [_page(total="2") for _ in range(20)]
    session = GatewaySession(pages)
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError, match="1분"):
            await client.kac.flight_status(
                airport_code="GMP", searchday="20260929", max_pages=100,
            )
    windows = [(c.params.get("from_time"), c.params.get("to_time")) for c in session.calls]
    assert windows[-1][0] == windows[-1][1]


async def test_gateway_next_day_midnight_row_is_accepted_in_a_window() -> None:
    session = GatewaySession([
        _page(total="2"),
        _page(total="1"),
        _page(total="1", flight="KE002", scheduled="202609300000"),
        _empty(),
    ])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        flights = await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert flights[1].scheduled_at.isoformat() == "2026-09-30T00:00:00+09:00"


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
        _page(total="2"), _page(total="1"), _page(total="1", scheduled="202609291300"),
        _page(flight="KE002"),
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
    first = _page(total="1")
    second = _page(total="1", flight="KE002", scheduled="202609291300")
    body = second["response"]["body"]
    item = body["items"]["item"]
    if fault == "empty":
        body["items"] = None
    elif fault == "sum_mismatch":
        body["totalCount"] = "0"
        body["items"] = None
    elif fault == "outside_window":
        item["scheduledatetime"] = "202609291100"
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
    session = GatewaySession([_page(total="2"), first, second, _empty()])
    async with KrairportClient(kac_service_key="test-key", session=session, retries=0) as client:
        with pytest.raises(KrairportParseError):
            await client.kac.flight_status(airport_code="GMP", searchday="20260929")
    assert len(session.calls) == 3


async def test_gateway_budget_is_shared_between_directions() -> None:
    session = GatewaySession([_page(total="2"), _page(total="1")])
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
