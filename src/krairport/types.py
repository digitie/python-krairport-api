"""krairport 외부 연동용 공개 타입 alias."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from krairport.enums import Airport, Direction, Provider

ProviderCode = Literal["kac", "iiac"]
DirectionCode = Literal["arrival", "departure"]
AirportCodeText = str

ProviderLike = Provider | ProviderCode | str
DirectionLike = Direction | DirectionCode | str
AirportCodeLike = Airport | AirportCodeText

RawRecord = Mapping[str, Any]
CoordinateTuple = tuple[float, float]
GeoJsonPosition = tuple[float, float]

__all__ = [
    "AirportCodeLike",
    "AirportCodeText",
    "CoordinateTuple",
    "DirectionCode",
    "DirectionLike",
    "GeoJsonPosition",
    "ProviderCode",
    "ProviderLike",
    "RawRecord",
]
