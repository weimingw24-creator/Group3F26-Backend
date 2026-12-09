"""Authentication API controller."""

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
)

from pydantic import BaseModel, Field, SecretStr
from pymongo.errors import PyMongoError

from app.deps import (
    TOKEN_HEADER,
    get_auth_service,
    require_session,
)

from app.services.auth import (
    AuthService,
    AuthSession,
)


router = APIRouter(
    prefix="/api/auth",
    tags=["authentication"],
)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3)
    password: SecretStr = Field(
        min_length=1,
        max_length=128,
    )


@router.post("/login")
def login(
    payload: LoginRequest,
    auth: AuthService = Depends(get_auth_service),
):
    try:
        token = auth.login(
            payload.email,
            payload.password.get_secret_value(),
        )

        session = (
            auth.get_session(token)
            if token is not None
            else None
        )

    except PyMongoError:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable.",
        ) from None

    if token is None or session is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password.",
        )

    return {
        "message": "Sign in successful.",
        "token": token,
        "user": {
            "driverId": session.driver_id,
            "fullName": session.name,
            "email": session.email,
            "role": session.role,
        },
    }


@router.get("/me")
def current_user(
    session: AuthSession = Depends(require_session),
):
    return {
        "user": {
            "driverId": session.driver_id,
            "fullName": session.name,
            "email": session.email,
            "role": session.role,
        },
    }


@router.post("/logout")
def logout(
    token: str = Header(alias=TOKEN_HEADER),
    session: AuthSession = Depends(require_session),
    auth: AuthService = Depends(get_auth_service),
):
    auth.logout(token)

    return {
        "message": "Signed out successfully.",
    }