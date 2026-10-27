"""Domain errors. Raised anywhere; mapped to HTTP status codes in the API layer only."""


class PBError(Exception):
    code = "INTERNAL_ERROR"

    def __init__(self, message: str = "Something went wrong") -> None:
        super().__init__(message)
        self.message = message


class DataUnavailableError(PBError):
    """Backend data could not be fetched (outage, timeout, plan limits, empty data)."""

    code = "DATA_UNAVAILABLE"


class SymbolNotFoundError(PBError):
    code = "SYMBOL_NOT_FOUND"


class NotFoundError(PBError):
    code = "NOT_FOUND"


class InvalidRequestError(PBError):
    code = "VALIDATION_ERROR"


class UnauthorizedError(PBError):
    code = "UNAUTHORIZED"


class ForbiddenError(PBError):
    code = "FORBIDDEN"


class RateLimitedError(PBError):
    code = "RATE_LIMITED"

    def __init__(self, message: str, retry_after_s: int) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class GuardrailError(PBError):
    """Generated content failed compliance checks and could not be repaired."""

    code = "GUARDRAIL_FAILED"

    def __init__(self, message: str, flags: list[str]) -> None:
        super().__init__(message)
        self.flags = flags


class LLMError(PBError):
    code = "LLM_UNAVAILABLE"


class PromptError(PBError):
    code = "PROMPT_ERROR"
