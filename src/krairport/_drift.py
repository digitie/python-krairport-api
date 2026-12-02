"""원천 응답 형식 변경(schema drift) 감지.

공급자가 필드 이름을 바꾸면 `first_value(row, "옛이름")`은 오류 없이 None을 돌려준다.
그래서 응답(페이지) 단위로 "모델 필드가 읽는 원천 키가 모든 행에서 하나도 없는지"를 본다.
키가 있고 값이 빈 것(`""`, null)은 정상 결측이다. 일부 행에서만 키가 없는 것도 희소 필드로 본다.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from krairport.exceptions import KrairportSchemaDriftError

SchemaDriftMode = Literal["raise", "warn"]

_MAX_UNEXPECTED_KEYS = 10
_LOGGER = logging.getLogger("krairport")


@dataclass(frozen=True)
class SourceFields:
    """한 원천 operation이 보내는 모델 필드 → 원천 키(alias) 표.

    `fields`에는 원천이 매 응답에 키를 싣는 필드만 둔다. 문서상 선택이거나 실제 응답에 없는
    필드는 빼고 `known_keys`에만 둔다(처음 보는 키 목록에서 제외하기 위해서).
    """

    endpoint: str
    fields: Mapping[str, tuple[str, ...]]
    known_keys: frozenset[str] = field(default_factory=frozenset)


def validate_schema_drift_mode(mode: str) -> SchemaDriftMode:
    if mode == "raise":
        return "raise"
    if mode == "warn":
        return "warn"
    raise ValueError("schema_drift는 'raise' 또는 'warn'이어야 합니다.")


def check_schema_drift(
    rows: Sequence[Mapping[str, Any]],
    spec: SourceFields,
    mode: SchemaDriftMode = "raise",
) -> None:
    """행이 1개 이상인 응답에서 선언 필드의 alias가 모든 행에 없으면 형식 변경으로 본다."""

    if not rows:
        return
    present: set[str] = set()
    for row in rows:
        present.update(str(key) for key in row)
    missing = {
        name: aliases
        for name, aliases in spec.fields.items()
        if not any(alias in present for alias in aliases)
    }
    if not missing:
        return
    known = spec.known_keys.union(*spec.fields.values())
    unexpected = tuple(sorted(present - known))[:_MAX_UNEXPECTED_KEYS]
    error = KrairportSchemaDriftError(spec.endpoint, missing, unexpected)
    if mode == "warn":
        _LOGGER.warning("%s", error)
        return
    raise error
