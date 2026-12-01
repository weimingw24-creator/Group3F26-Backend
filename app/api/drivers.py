"""Driver API controller.

Azure DevOps Task AB#54.
"""

from typing import Protocol

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Request,
    status,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
)

from app.models.driver import Driver


router = APIRouter(
    prefix="/api/drivers",
    tags=["drivers"]
)


class RegisterDriverRequest(BaseModel):
    """Request payload for driver registration."""

    model_config = ConfigDict(
        populate_by_name=True
    )

    full_name: str = Field(
        alias="fullName",
        min_length=1
    )

    email: str = Field(min_length=3)

    password: SecretStr = Field(
        min_length=8,
        max_length=128
    )


class DriverService(Protocol):
    """Interface for driver business operations."""

    def register_driver(
        self,
        full_name: str,
        email: str,
        password: str
    ) -> Driver:
        ...

    def list_drivers(self) -> list[Driver]:
        ...

    def get_driver(
        self,
        driver_id: str
    ) -> Driver | None:
        ...


def get_driver_service(
    request: Request
) -> DriverService:
    service = getattr(
        request.app.state,
        "driver_service",
        None
    )

    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Driver service unavailable."
        )

    return service


def require_employee(
    request: Request,
    token: str | None = Header(
        default=None,
        alias="X-Auth-Token"
    )
):
    """Allow only authenticated employees."""

    if not token or not token.strip():
        raise HTTPException(
            status_code=401,
            detail="Authentication required."
        )

    auth = getattr(
        request.app.state,
        "auth",
        None
    )

    if auth is None:
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable."
        )

    session = auth.get_session(token)

    if session is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token."
        )

    if isinstance(session, dict):
        role = session.get("role")
    else:
        role = getattr(session, "role", None)

    role = getattr(role, "value", role)

    if str(role).lower() != "employee":
        raise HTTPException(
            status_code=403,
            detail="Employee access required."
        )

    return session


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED
)
def register_driver(
    payload: RegisterDriverRequest,
    service: DriverService = Depends(
        get_driver_service
    )
):
    """Register a new driver account."""

    driver = service.register_driver(
        full_name=payload.full_name.strip(),
        email=payload.email.strip().lower(),
        password=payload.password.get_secret_value()
    )

    return {
        "message": "Driver registered successfully.",
        "driver": driver.to_dict()
    }


@router.get("")
def list_drivers(
    employee=Depends(require_employee),
    service: DriverService = Depends(
        get_driver_service
    )
):
    """Return registered drivers to employees."""

    drivers = service.list_drivers()

    return {
        "drivers": [
            driver.to_dict()
            for driver in drivers
        ]
    }


@router.get("/{driver_id}")
def get_driver(
    driver_id: str,
    employee=Depends(require_employee),
    service: DriverService = Depends(
        get_driver_service
    )
):
    """Return an individual driver's details."""

    driver = service.get_driver(driver_id)

    if driver is None:
        raise HTTPException(
            status_code=404,
            detail="Driver not found."
        )

    return {
        "driver": driver.to_dict()
    }