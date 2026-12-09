"""Driver API controller.

Azure DevOps AB#54 and AB#30.
"""

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Response,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
)

from pymongo.errors import PyMongoError

from app.deps import (
    get_driver_service,
    require_employee,
    require_session,
)

from app.services.auth import AuthSession

from app.services.drivers import (
    DriverService,
    DuplicateEmailError,
)


router = APIRouter(
    prefix="/api/drivers",
    tags=["drivers"],
)


class RegisterDriverRequest(BaseModel):

    model_config = ConfigDict(
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    full_name: str = Field(
        alias="fullName",
        min_length=1,
    )

    email: str = Field(min_length=3)

    phone: str | None = None

    password: SecretStr = Field(
        min_length=8,
        max_length=128,
    )


@router.post("/register", status_code=201)
def register_driver(
    payload: RegisterDriverRequest,
    response: Response,
    service: DriverService = Depends(
        get_driver_service
    ),
):
    try:
        driver = service.register_driver(
            full_name=payload.full_name,
            email=payload.email,
            password=payload.password.get_secret_value(),
            phone=payload.phone,
        )

    except DuplicateEmailError:
        raise HTTPException(
            status_code=409,
            detail="Email already registered.",
        ) from None

    except (ValidationError, ValueError):
        raise HTTPException(
            status_code=400,
            detail="Invalid registration information.",
        ) from None

    except PyMongoError:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable.",
        ) from None

    response.headers["Location"] = (
        f"/api/drivers/{driver.driver_id}"
    )

    return {
        "message": "Driver registered successfully.",
        "driver": driver.to_dict(),
    }


@router.get("")
@router.get("/list")
def list_drivers(
    employee: AuthSession = Depends(
        require_employee
    ),
    service: DriverService = Depends(
        get_driver_service
    ),
):
    """Return the driver list to employees only."""

    try:
        drivers = service.list_drivers()

    except PyMongoError:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable.",
        ) from None

    return {
        "drivers": [
            driver.to_dict()
            for driver in drivers
        ],
    }


@router.get("/{driver_id}")
def get_driver(
    driver_id: str,
    session: AuthSession = Depends(
        require_session
    ),
    service: DriverService = Depends(
        get_driver_service
    ),
):
    """Employees can view drivers.

    Drivers can only view their own profile.
    """

    if session.role != "Employee":
        if (
            session.role != "Driver"
            or session.driver_id != driver_id
        ):
            raise HTTPException(
                status_code=403,
                detail="Access denied.",
            )

    try:
        driver = service.get_driver(driver_id)

    except PyMongoError:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable.",
        ) from None

    if driver is None:
        raise HTTPException(
            status_code=404,
            detail="Driver not found.",
        )

    return {
        "driver": driver.to_dict(),
    }