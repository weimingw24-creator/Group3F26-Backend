"""Automated tests for the Driver model - AB#55."""

import pytest
from pydantic import ValidationError

from app.models.driver import Driver


def make_driver(**overrides):
    data = {
        "full_name": "Test Driver",
        "email": "test@example.com",
        "password_hash": "test_hash",
    }

    data.update(overrides)
    return Driver(**data)


def test_create_driver():
    driver = make_driver()

    assert driver.full_name == "Test Driver"
    assert driver.role == "Driver"
    assert driver.is_active is True
    assert len(driver.driver_id) == 32


def test_email_normalization():
    driver = make_driver(
        email="  TEST@example.com  "
    )

    assert driver.email == "test@example.com"


def test_password_hash_hidden():
    driver = make_driver()
    public = driver.to_dict()

    assert "passwordHash" not in public
    assert "password_hash" not in public


def test_database_round_trip():
    driver = make_driver()
    document = driver.to_document()

    assert document["passwordHash"] == "test_hash"
    assert Driver.from_dict(document) == driver


def test_oauth_account():
    driver = make_driver(password_hash=None)

    assert driver.password_hash is None
    assert driver.to_document()["passwordHash"] is None
    assert Driver.from_dict(driver.to_document()) == driver


def test_employee_role():
    driver = make_driver(role="employee")

    assert driver.role == "Employee"


def test_invalid_role():
    with pytest.raises(ValidationError):
        make_driver(role="administrator")


def test_phone_number():
    driver = make_driver(phone="5195550100")

    assert driver.phone == "5195550100"


def test_invalid_email():
    with pytest.raises(ValidationError):
        make_driver(email="invalid-email")


def test_blank_name():
    with pytest.raises(ValidationError):
        make_driver(full_name="   ")


def test_blank_password_hash():
    with pytest.raises(ValidationError):
        make_driver(password_hash="   ")


def test_legacy_csharp_fields():
    driver = Driver.from_dict({
        "Id": "legacy-driver-id",
        "Name": "Legacy Driver",
        "Email": "legacy@example.com",
        "Phone": "5195550100",
        "PasswordHash": None,
        "Role": "Employee",
        "RegisteredAt": "2026-11-01T12:00:00Z",
    })

    assert driver.driver_id == "legacy-driver-id"
    assert driver.full_name == "Legacy Driver"
    assert driver.role == "Employee"
    assert driver.phone == "5195550100"
    assert driver.password_hash is None
    assert driver.created_at.year == 2026