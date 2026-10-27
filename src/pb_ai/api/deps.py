"""FastAPI dependencies: container access + service-token / caller auth."""

from typing import Annotated, cast

from fastapi import Depends, Header, Request

from pb_ai.container import Container
from pb_ai.core.auth import Caller, parse_caller, verify_service_token


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


ContainerDep = Annotated[Container, Depends(get_container)]


async def require_service_token(
    container: ContainerDep, authorization: Annotated[str | None, Header()] = None
) -> None:
    verify_service_token(authorization, container.settings.service_token.get_secret_value())


async def get_caller(
    _: Annotated[None, Depends(require_service_token)],
    x_user_id: Annotated[str | None, Header()] = None,
    x_user_tier: Annotated[str | None, Header()] = None,
) -> Caller:
    return parse_caller(x_user_id, x_user_tier)


CallerDep = Annotated[Caller, Depends(get_caller)]
