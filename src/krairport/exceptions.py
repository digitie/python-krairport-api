"""krairport 예외 계층."""

from __future__ import annotations


class KrairportError(Exception):
    """모든 krairport 오류의 기본 예외."""


class KrairportAuthError(KrairportError):
    """인증 실패 또는 서비스키 누락/오류."""


class KrairportRequestError(KrairportError):
    """선택한 공급자에 맞지 않는 요청 파라미터 오류."""


class KrairportRateLimitError(KrairportError):
    """공급자가 quota/rate limit 때문에 요청을 거부한 오류.

    `retry_after`는 공급자가 HTTP `Retry-After`로 알려 준 대기 시간(초)이다.
    알려 주지 않았으면 `None`. `provider_code`는 공급자 결과 코드다: 공공데이터 GW `22`는
    일일 호출량 초과, `23`은 초당 호출 제한이다. HTTP 429처럼 코드가 없으면 `None`.
    """

    def __init__(
        self, *args: object, retry_after: float | None = None, provider_code: str | None = None,
    ) -> None:
        super().__init__(*args)
        self.retry_after = retry_after
        self.provider_code = provider_code


class KrairportNetworkError(KrairportError):
    """공급자 호출 중 발생한 네트워크 오류."""


class KrairportServerError(KrairportError):
    """공급자가 서버 측 또는 예상하지 못한 오류를 반환한 경우.

    `retry_after`는 HTTP 503 등의 `Retry-After`(초)다. 알려 주지 않았으면 `None`.
    """

    def __init__(self, *args: object, retry_after: float | None = None) -> None:
        super().__init__(*args)
        self.retry_after = retry_after


class KrairportParseError(KrairportError):
    """공급자 응답을 기대 구조로 파싱하지 못한 경우."""


class KrairportUnknownAirportError(KrairportParseError):
    """원천 행의 공항 이름이 번들 공항표의 어느 공항과도 맞지 않는다(미지·미지원 공항).

    필드 누락·형식 변경과 달리 행 자체는 온전하다.
    공항 범위로 거르는 소비자가 이 행만 건너뛸 수 있게 구분한다.
    """


class KrairportSchemaDriftError(KrairportParseError):
    """원천 응답 형식이 바뀌어 모델 필드의 원천 키가 페이지 전체에서 사라진 경우.

    `endpoint`는 원천 operation, `missing_fields`는 사라진 모델 필드 → 그 필드가 읽는 원천 키
    (alias) 목록, `unexpected_keys`는 응답에서 처음 보는 키 일부다. `unverified_fields`는
    실응답으로 확인하지 못한 필드(표가 틀렸을 수 있음)다. 값은 담지 않는다.
    """

    def __init__(
        self,
        endpoint: str,
        missing_fields: dict[str, tuple[str, ...]],
        unexpected_keys: tuple[str, ...] = (),
        *,
        unverified_fields: tuple[str, ...] = (),
    ) -> None:
        missing = "; ".join(
            f"{field}({'|'.join(aliases)})" + ("[미검증]" if field in unverified_fields else "")
            for field, aliases in missing_fields.items()
        )
        message = f"{endpoint}: 원천 응답에서 필드가 사라졌습니다 — {missing}"
        if unexpected_keys:
            message += f" / 처음 보는 키: {', '.join(unexpected_keys)}"
        super().__init__(message)
        self.endpoint = endpoint
        self.missing_fields = missing_fields
        self.unexpected_keys = unexpected_keys
        self.unverified_fields = unverified_fields


class KrairportSchemaDriftWarning(UserWarning):
    """`schema_drift="warn"`이거나 미검증 필드만 사라졌을 때 형식 변경을 알리는 경고."""


class UnsupportedAirportError(KrairportRequestError):
    """요청한 공항/공급자 조합을 지원하지 않는 경우."""
