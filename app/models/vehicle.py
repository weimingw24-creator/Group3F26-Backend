"""Vehicle entity.

Azure Boards Task #56 `Vehicle - app/models/vehicle.py` (PBI #15 Manage Vehicle).

A vehicle is bound to exactly one driver (``owner_id``) and is reused by every
trip that driver records (``DriverSession.vehicle_id`` / ``vehicle_label``).

Same conventions as the other models: stdlib dataclass (zero dependencies),
snake_case attributes, ``to_dict()`` emits camelCase for the API / frontend,
``from_dict()`` accepts camelCase or snake_case.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

#: Plate: 2-10 chars after normalising, letters/digits with optional single
#: spaces or hyphens between them (covers Ontario "ABCD 123" style plates).
PLATE_PATTERN = re.compile(r"^[A-Z0-9](?:[A-Z0-9]|[ -](?=[A-Z0-9])){1,9}$")
MAX_TEXT_LENGTH = 40


class VehicleValidationError(ValueError):
    """Raised when vehicle input is missing or invalid (maps to HTTP 400)."""


def normalize_plate(raw: Any) -> str:
    """Trim, upper-case and collapse inner whitespace: ' abcd  123 ' -> 'ABCD 123'."""
    return " ".join(str(raw or "").upper().split())


def _clean_text(raw: Any, label: str) -> str:
    text = " ".join(str(raw or "").split())
    if not text:
        raise VehicleValidationError(f"{label} is required.")
    if len(text) > MAX_TEXT_LENGTH:
        raise VehicleValidationError(f"{label} must be at most {MAX_TEXT_LENGTH} characters.")
    return text


def validate_details(plate: Any, make: Any, model: Any) -> tuple[str, str, str]:
    """Validate + normalise the user-editable fields. Returns (plate, make, model)."""
    clean_plate = normalize_plate(plate)
    if not clean_plate:
        raise VehicleValidationError("Plate is required.")
    if not PLATE_PATTERN.match(clean_plate):
        raise VehicleValidationError(
            "Plate must be 2-10 letters/digits (single spaces or hyphens allowed)."
        )
    return clean_plate, _clean_text(make, "Make"), _clean_text(model, "Model")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Vehicle:
    """A driver's registered vehicle."""

    owner_id: str
    plate: str
    make: str
    model: str
    vehicle_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime | None = None

    @classmethod
    def create(cls, owner_id: str, plate: Any, make: Any, model: Any) -> "Vehicle":
        """Build a new, validated vehicle for ``owner_id``."""
        owner = str(owner_id or "").strip()
        if not owner:
            raise VehicleValidationError("Owner is required.")
        clean_plate, clean_make, clean_model = validate_details(plate, make, model)
        return cls(owner_id=owner, plate=clean_plate, make=clean_make, model=clean_model)

    def update(self, plate: Any = None, make: Any = None, model: Any = None) -> None:
        """Partial update: fields passed as None keep their current value."""
        clean_plate, clean_make, clean_model = validate_details(
            self.plate if plate is None else plate,
            self.make if make is None else make,
            self.model if model is None else model,
        )
        self.plate, self.make, self.model = clean_plate, clean_make, clean_model
        self.updated_at = _utcnow()

    def is_owned_by(self, driver_id: str) -> bool:
        return self.owner_id == driver_id

    @property
    def label(self) -> str:
        """Display text stored on trips as ``DriverSession.vehicle_label``."""
        return f"{self.make} {self.model} ({self.plate})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "vehicleId": self.vehicle_id,
            "ownerId": self.owner_id,
            "plate": self.plate,
            "make": self.make,
            "model": self.model,
            "label": self.label,
            "createdAt": self.created_at.isoformat(),
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Vehicle":
        """Rebuild from a stored document (camelCase or snake_case keys)."""

        def pick(*names: str, default: Any = None) -> Any:
            for name in names:
                if name in data:
                    return data[name]
            return default

        created = pick("createdAt", "created_at")
        updated = pick("updatedAt", "updated_at")
        return cls(
            vehicle_id=str(pick("vehicleId", "vehicle_id", "_id", default=uuid.uuid4().hex)),
            owner_id=str(pick("ownerId", "owner_id", default="")),
            plate=normalize_plate(pick("plate", default="")),
            make=str(pick("make", default="")),
            model=str(pick("model", default="")),
            created_at=_parse_dt(created) or _utcnow(),
            updated_at=_parse_dt(updated),
        )


def _parse_dt(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))
