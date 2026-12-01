"""Unit tests for app/models/vehicle.py (AB#56)."""

import pytest

from app.models.vehicle import Vehicle, VehicleValidationError, normalize_plate


def test_create_normalises_fields():
    v = Vehicle.create("driver-1", "  abcd  123 ", " Toyota ", "Corolla")
    assert (v.plate, v.make, v.model, v.owner_id) == ("ABCD 123", "Toyota", "Corolla", "driver-1")
    assert v.label == "Toyota Corolla (ABCD 123)"
    assert v.vehicle_id and v.updated_at is None


@pytest.mark.parametrize(
    "plate, make, model",
    [
        ("", "Toyota", "Corolla"),
        ("ABC123", "", "Corolla"),
        ("ABC123", "Toyota", "   "),
        ("A", "Toyota", "Corolla"),
        ("ABC$123", "Toyota", "Corolla"),
        ("ABCDEFGHIJK", "Toyota", "Corolla"),
        ("ABC123", "T" * 41, "Corolla"),
    ],
)
def test_create_rejects_invalid(plate, make, model):
    with pytest.raises(VehicleValidationError):
        Vehicle.create("driver-1", plate, make, model)


def test_create_requires_owner():
    with pytest.raises(VehicleValidationError):
        Vehicle.create("", "ABC123", "Toyota", "Corolla")


def test_update_is_partial_and_stamped():
    v = Vehicle.create("driver-1", "ABC123", "Toyota", "Corolla")
    v.update(model="Camry")
    assert (v.plate, v.make, v.model) == ("ABC123", "Toyota", "Camry")
    assert v.updated_at is not None


def test_update_rejects_invalid_without_changing():
    v = Vehicle.create("driver-1", "ABC123", "Toyota", "Corolla")
    with pytest.raises(VehicleValidationError):
        v.update(make="")
    assert v.make == "Toyota"


def test_to_dict_is_camel_case_and_round_trips():
    v = Vehicle.create("driver-1", "ABC-123", "Honda", "Civic")
    d = v.to_dict()
    assert set(d) == {"vehicleId", "ownerId", "plate", "make", "model", "label", "createdAt", "updatedAt"}
    back = Vehicle.from_dict(d)
    assert back == v


def test_ownership_and_normalize_plate():
    v = Vehicle.create("driver-1", "abc123", "Honda", "Civic")
    assert v.is_owned_by("driver-1") and not v.is_owned_by("driver-2")
    assert normalize_plate(None) == ""
