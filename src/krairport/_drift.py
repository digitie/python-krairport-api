"""원천 응답 형식 변경(schema drift) 감지.

공급자가 필드 이름을 바꾸면 `first_value(row, "옛이름")`은 오류 없이 None을 돌려준다.
그래서 응답(페이지) 단위로 "모델 필드가 읽는 원천 키가 모든 행에서 하나도 없는지"를 본다.
키가 있고 값이 빈 것(`""`, null)은 정상 결측이다. 일부 행에서만 키가 없는 것도 희소 필드로 본다.
알려진 키 밖의 새 키는 실패 사유가 아니고, 실패할 때 메시지에만 싣는다(최대 10개).

## 검증된 필드와 미검증 필드

- 검증: 실제 응답 표본(`tests/data/live_20261202/`, `tests/fixtures/*observed*`)으로 키가 온다는
  것을 확인한 필드. 사라지면 클라이언트 모드(기본 `schema_drift="raise"`)를 따른다.
- 미검증(`SourceFields(verified=False)` 또는 `unverified`에 든 필드): 접속 불가·키 미승인으로
  실응답을 뜨지 못해 파서 alias로만 아는 필드. 표가 틀렸을 수 있으므로 사라져도 모드와 무관하게
  `KrairportSchemaDriftWarning` 경고만 낸다. 검증된 필드와 함께 사라지면 예외 메시지에
  `[미검증]`으로 실린다.

어떤 경우든 형식 변경을 찾으면 `krairport` logger에 WARNING을 남긴다(키 이름만, 값 없음).
`warnings`의 기본 필터는 같은 위치 경고를 한 번만 보여 주므로 장기 수집기는 logger를 본다.

미검증 필드를 검증으로 올리는 법:

1. 그 서비스가 승인된 키로 읽기 전용 GET을 한두 번 해 실제 응답을 뜬다(키는 출력하지 않는다).
2. 행 몇 개를 `tests/data/live_<YYYYMMDD>/`에 남기고 그 폴더 README에 출처를 적는다.
3. `providers/_source_fields.py`에서 그 표의 `verified=False`(또는 `unverified`의 필드)를 지우고,
   실측과 다른 alias는 파서와 표를 함께 실측에 맞춘다. 원천이 통째로 안 보내는 필드는 표에서 빼고
   `known_keys`로 옮긴다.
4. `tests/test_schema_drift.py`에 새 표본이 현재 표와 맞는다는 시험을 더한다.
"""

from __future__ import annotations

import logging
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from krairport.exceptions import KrairportSchemaDriftError, KrairportSchemaDriftWarning

SchemaDriftMode = Literal["raise", "warn"]
SCHEMA_DRIFT_MODES: tuple[SchemaDriftMode, ...] = ("raise", "warn")

_MAX_UNEXPECTED_KEYS = 10
logger = logging.getLogger("krairport")


@dataclass(frozen=True)
class SourceFields:
    """한 원천 operation이 보내는 모델 필드 → 원천 키(alias) 표.

    `fields`에는 원천이 매 응답에 키를 싣는 필드만 둔다. 원천이 보내지 않거나 생략할 수 있는
    필드의 키는 `known_keys`에만 둔다(처음 보는 키 목록에서 빼기 위해서).
    """

    endpoint: str
    fields: Mapping[str, tuple[str, ...]]
    known_keys: frozenset[str] = field(default_factory=frozenset)
    #: False면 `fields` 전부가 미검증이다(실응답 표본 없음).
    verified: bool = True
    #: `verified=True`인 표에서 개별로 미검증인 필드 이름.
    unverified: frozenset[str] = field(default_factory=frozenset)

    def is_verified(self, name: str) -> bool:
        return self.verified and name not in self.unverified


def validate_schema_drift_mode(mode: str) -> SchemaDriftMode:
    if mode == "raise":
        return "raise"
    if mode == "warn":
        return "warn"
    raise ValueError(f"schema_drift는 {SCHEMA_DRIFT_MODES} 중 하나여야 합니다: {mode!r}")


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
    unverified = tuple(name for name in missing if not spec.is_verified(name))
    error = KrairportSchemaDriftError(
        spec.endpoint, missing, unexpected, unverified_fields=unverified
    )
    logger.warning("%s", error)
    # 미검증 필드만 사라졌으면 표가 틀렸을 수 있으므로 모드와 무관하게 경고만 낸다.
    if mode == "warn" or len(unverified) == len(missing):
        warnings.warn(str(error), KrairportSchemaDriftWarning, stacklevel=3)
        return
    raise error
