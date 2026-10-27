"""Domain error → HTTP mapping. The only place status codes are decided."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from pb_ai.core.errors import (
    DataUnavailableError,
    ForbiddenError,
    GuardrailError,
    InvalidRequestError,
    LLMError,
    NotFoundError,
    PBError,
    RateLimitedError,
    SymbolNotFoundError,
    UnauthorizedError,
)
from pb_ai.core.logging import get_logger

log = get_logger(__name__)

_STATUS: list[tuple[type[PBError], int]] = [
    (UnauthorizedError, 401),
    (ForbiddenError, 403),
    (SymbolNotFoundError, 404),
    (NotFoundError, 404),
    (InvalidRequestError, 400),
    (RateLimitedError, 429),
    (GuardrailError, 422),
    (DataUnavailableError, 503),
    (LLMError, 503),
]


def _body(code: str, message: str, **extra: object) -> dict[str, object]:
    return {"error": {"code": code, "message": message, **extra}}


async def _pb_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, PBError)
    status = next((s for cls, s in _STATUS if isinstance(exc, cls)), 500)
    if status == 500:
        log.error("unmapped_domain_error", code=exc.code)
    headers: dict[str, str] = {}
    extra: dict[str, object] = {}
    if isinstance(exc, RateLimitedError):
        headers["Retry-After"] = str(exc.retry_after_s)
    if isinstance(exc, GuardrailError):
        extra["flags"] = exc.flags
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(_body(exc.code, exc.message, **extra), status_code=status, headers=headers)


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    details = [
        {"loc": [str(p) for p in e.get("loc", ())], "message": e.get("msg", "")}
        for e in exc.errors()
    ]
    return JSONResponse(
        _body("VALIDATION_ERROR", "Request validation failed", details=details), status_code=422
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(PBError, _pb_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
