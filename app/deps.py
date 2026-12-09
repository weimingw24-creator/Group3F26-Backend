"""Shared authentication and service dependencies."""

from fastapi import (
    Depends,
    Header,
    HTTPException,
    Request,
)

from pymongo.errors import PyMongoError

from app.services.auth import AuthService, AuthSession
from app.services.drivers import DriverService


TOKEN_HEADER = "X-Auth-Token"


def get_driver_service(request: Request) -> DriverService:
    service = getattr(
        request.app.state,
        "driver_service",
        None,
    )

    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Driver service unavailable.",
        )

    return service


def get_auth_service(request: Request) -> AuthService:
    auth = getattr(
        request.app.state,
        "auth",
        None,
    )

    if auth is None:
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable.",
        )

    return auth


def require_session(
    auth: AuthService = Depends(get_auth_service),
    token: str | None = Header(
        default=None,
        alias=TOKEN_HEADER,
    ),
) -> AuthSession:

    if not token or not token.strip():
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    try:
        session = auth.get_session(token)

    except PyMongoError:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable.",
        ) from None

    if session is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token.",
        )

    return session


def require_employee(
    session: AuthSession = Depends(require_session),
) -> AuthSession:

    if session.role != "Employee":
        raise HTTPException(
            status_code=403,
            detail="Employee access required.",
        )

    return session