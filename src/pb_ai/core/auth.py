"""Service-to-service auth. NestJS calls us with `Authorization: Bearer <SERVICE_TOKEN>` plus
`X-User-Id` / `X-User-Tier`. The user headers are trusted only after the token checks out."""

import hmac
import re
from dataclasses import dataclass

from pb_ai.core.errors import InvalidRequestError, UnauthorizedError
from pb_ai.core.logging import get_logger

log = get_logger(__name__)

_USER_ID = re.compile(r"^[A-Za-z0-9_\-:.@]{1,128}$")
_TIER = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")


@dataclass(frozen=True)
class Caller:
    user_id: str
    tier: str


def verify_service_token(authorization: str | None, expected: str) -> None:
    if not expected:
        log.error("service_token_not_configured")
        raise UnauthorizedError("Service token not configured")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        token.strip().encode(), expected.encode()
    ):
        raise UnauthorizedError("Missing or invalid service token")


def parse_caller(user_id: str | None, tier: str | None) -> Caller:
    if not user_id or not _USER_ID.fullmatch(user_id):
        raise InvalidRequestError("Missing or invalid X-User-Id header")
    if not tier or not _TIER.fullmatch(tier):
        raise InvalidRequestError("Missing or invalid X-User-Tier header")
    return Caller(user_id=user_id, tier=tier.lower())
