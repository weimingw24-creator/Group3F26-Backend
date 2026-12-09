"""Vehicle HTTP layer (VehicleApiController).

Azure Boards Task #57 `VehicleApiController - app/api/vehicles.py`
(PBI #15 "As a driver, I want to manage my vehicle information").

Endpoints (all need the ``X-Auth-Token`` header; a driver only ever sees
their own vehicles):

    GET  /api/vehicles               list the caller's vehicles
    POST /api/vehicles               add a vehicle   {plate, make, model} -> 201
    GET  /api/vehicles/{vehicleId}   one owned vehicle
    PUT  /api/vehicles/{vehicleId}   update plate/make/model (partial)

Errors follow the team contract: ``{"message": "..."}`` with 400 / 401 / 404 / 409.
Another driver's vehicle answers 404, so ids can't be probed.

Wiring (integrator, in app/main.py):

    from app.api import vehicles
    app.include_router(vehicles.router)

Vehicles are owned by the account's ``driverId`` (resolved through AuthService).
Storage is in-memory for Sprint 1; a Mongo store only needs the same
methods as ``InMemoryVehicleStore`` and can be swapped in with
``app.dependency_overrides[vehicles.get_vehicle_store]``.
Trip start (analytics.py, #59) should call ``get_owned_vehicle()`` so only
owned vehicles can be selected for recording (PBI #15 AC7).
"""

from __future__ import annotations

import threading
from typing import Any, Protocol

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from app.models.vehicle import Vehicle, VehicleValidationError, normalize_plate

router = APIRouter(prefix="/api/vehicles", tags=["vehicles"])


# --------------------------------------------------------------------------- store


class VehicleStore(Protocol):
    def list_by_owner(self, owner_id: str) -> list[Vehicle]: ...
    def get(self, vehicle_id: str) -> Vehicle | None: ...
    def find_by_plate(self, plate: str) -> Vehicle | None: ...
    def save(self, vehicle: Vehicle) -> Vehicle: ...


class InMemoryVehicleStore:
    """Thread-safe in-process store (demo data; lost on restart)."""

    def __init__(self) -> None:
        self._items: dict[str, Vehicle] = {}
        self._lock = threading.Lock()

    def list_by_owner(self, owner_id: str) -> list[Vehicle]:
        with self._lock:
            owned = [v for v in self._items.values() if v.owner_id == owner_id]
        return sorted(owned, key=lambda v: v.created_at)

    def get(self, vehicle_id: str) -> Vehicle | None:
        with self._lock:
            return self._items.get(vehicle_id)

    def find_by_plate(self, plate: str) -> Vehicle | None:
        wanted = normalize_plate(plate)
        with self._lock:
            return next((v for v in self._items.values() if v.plate == wanted), None)

    def save(self, vehicle: Vehicle) -> Vehicle:
        with self._lock:
            self._items[vehicle.vehicle_id] = vehicle
        return vehicle

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


_store = InMemoryVehicleStore()


def get_vehicle_store() -> VehicleStore:
    return _store


# ---------------------------------------------------------------------------- auth


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"message": message})


def get_current_driver_id(request: Request, x_auth_token: str | None = Header(default=None)) -> str:
    """Resolve the signed-in driver's id from ``X-Auth-Token``.

    Uses the app's AuthService (``app.state.auth``, PBI #22) so vehicles belong
    to the driver account and survive sign-out/sign-in. Without an AuthService
    (router-only unit tests) the token itself stands in for the driver id.
    """
    token = (x_auth_token or "").strip()
    if not token:
        raise ApiError(401, "Sign in required.")
    auth = getattr(request.app.state, "auth", None)
    lookup = getattr(auth, "get_session", None)
    if not callable(lookup):
        return token
    try:
        session = lookup(token)
    except Exception:
        raise ApiError(503, "Authentication service unavailable.")
    if session is None:
        raise ApiError(401, "Session expired or invalid. Please sign in again.")
    return str(session.driver_id)


def _driver_or_error(request: Request, x_auth_token: str | None = Header(default=None)) -> str | JSONResponse:
    try:
        return get_current_driver_id(request, x_auth_token)
    except ApiError as exc:
        return _error(exc.status, exc.message)


# ------------------------------------------------------------------------- helpers


def get_owned_vehicle(store: VehicleStore, driver_id: str, vehicle_id: str) -> Vehicle | None:
    """Return the vehicle only if ``driver_id`` owns it (used by trip start too)."""
    vehicle = store.get(vehicle_id)
    if vehicle is None or not vehicle.is_owned_by(driver_id):
        return None
    return vehicle


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise ApiError(400, "Request body must be valid JSON.")
    if not isinstance(body, dict):
        raise ApiError(400, "Request body must be a JSON object.")
    return body


def _plate_taken(store: VehicleStore, plate: Any, except_id: str | None = None) -> bool:
    existing = store.find_by_plate(normalize_plate(plate))
    return existing is not None and existing.vehicle_id != except_id


# -------------------------------------------------------------------------- routes


@router.get("")
def list_vehicles(
    driver: str | JSONResponse = Depends(_driver_or_error),
    store: VehicleStore = Depends(get_vehicle_store),
):
    if isinstance(driver, JSONResponse):
        return driver
    return [v.to_dict() for v in store.list_by_owner(driver)]


@router.post("", status_code=201)
async def add_vehicle(
    request: Request,
    driver: str | JSONResponse = Depends(_driver_or_error),
    store: VehicleStore = Depends(get_vehicle_store),
):
    if isinstance(driver, JSONResponse):
        return driver
    try:
        body = await _json_body(request)
        vehicle = Vehicle.create(driver, body.get("plate"), body.get("make"), body.get("model"))
    except (ApiError, VehicleValidationError) as exc:
        return _error(getattr(exc, "status", 400), str(exc))
    if _plate_taken(store, vehicle.plate):
        return _error(409, f"A vehicle with plate {vehicle.plate} is already registered.")
    return store.save(vehicle).to_dict()


@router.get("/{vehicle_id}")
def get_vehicle(
    vehicle_id: str,
    driver: str | JSONResponse = Depends(_driver_or_error),
    store: VehicleStore = Depends(get_vehicle_store),
):
    if isinstance(driver, JSONResponse):
        return driver
    vehicle = get_owned_vehicle(store, driver, vehicle_id)
    if vehicle is None:
        return _error(404, "Vehicle not found.")
    return vehicle.to_dict()


@router.put("/{vehicle_id}")
async def update_vehicle(
    vehicle_id: str,
    request: Request,
    driver: str | JSONResponse = Depends(_driver_or_error),
    store: VehicleStore = Depends(get_vehicle_store),
):
    if isinstance(driver, JSONResponse):
        return driver
    vehicle = get_owned_vehicle(store, driver, vehicle_id)
    if vehicle is None:
        return _error(404, "Vehicle not found.")
    try:
        body = await _json_body(request)
        if body.get("plate") is not None and _plate_taken(store, body["plate"], vehicle_id):
            return _error(409, f"A vehicle with plate {normalize_plate(body['plate'])} is already registered.")
        # validate on a copy so a rejected update leaves the stored vehicle untouched
        updated = Vehicle.from_dict(vehicle.to_dict())
        updated.update(body.get("plate"), body.get("make"), body.get("model"))
    except (ApiError, VehicleValidationError) as exc:
        return _error(getattr(exc, "status", 400), str(exc))
    return store.save(updated).to_dict()
